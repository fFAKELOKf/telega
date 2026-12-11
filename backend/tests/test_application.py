import asyncio
import csv
import io
import json
import os
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from stat import S_IMODE
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from openpyxl import load_workbook
from pydantic import SecretStr
from sqlalchemy import select
from telethon import errors, types

from app.config import Config
from app.db import Account, Chat, LocalAnalysis, Media, PreviewAnalysis
from app.files import BLOCK, DiskCache, owned_media, read_range, select_thumbnail
from app.indexing import PAGE
from app.main import create_app
from app.metadata import iso_date, metadata

from .fake_telegram import BYTES, CHANNEL_ID, DATE, JPEG, FakeTelegram, empty_message, message

HEADERS = {"X-TMB-Request": "1"}
BASE = "http://127.0.0.1:4173"
LOGIN = {"phone": "+10000000000", "api_id": 12, "api_hash": "a" * 32}


@asynccontextmanager
async def running(config, telegram):
    app = create_app(config, lambda path, *args, **kwargs: make_client(telegram, path))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
            assert (await client.get("/api/local")).status_code == 200
            client.headers.update(HEADERS)
            yield client, app


def make_client(fake, path):
    from pathlib import Path

    fake.path = Path(path)
    return fake


async def login(client):
    sent = await client.post("/api/auth/send-code", json=LOGIN)
    assert sent.status_code == 200, sent.text
    assert sent.json()["state"] == "code"
    result = await client.post("/api/auth/verify-code", json={"code": "12345"})
    assert result.status_code == 200, result.text
    return result.json()


async def select_chat(client, name="Общий архив"):
    result = await client.post("/api/chats/refresh")
    assert result.status_code == 200, result.text
    return next(
        item for item in (await client.get("/api/chats")).json()["items"] if item["title"] == name
    )


async def wait_for_job(client, job_id, status="done"):
    for _ in range(150):
        response = await client.get(f"/api/indexing/{job_id}/status")
        result = response.json()
        if result["status"] == status:
            return result
        assert result["status"] != "error" or status == "error", result
        await asyncio.sleep(0.025)
    pytest.fail(f"Job did not reach {status}: {result}")


async def index(client, chat, mode="full", **options):
    response = await client.post(f"/api/chats/{chat}/index", json={"mode": mode, **options})
    assert response.status_code == 200, response.text
    return await wait_for_job(client, response.json()["id"])


@pytest.fixture
async def app_context(tmp_path):
    async with running(Config(data_dir=tmp_path), FakeTelegram()) as context:
        yield context


@pytest.fixture
async def indexed(app_context):
    client, app = app_context
    await login(client)
    chat = await select_chat(client)
    job = await index(client, chat["id"])
    assert job["processed_messages"] == 6
    assert job["discovered_media"] == 5
    return client, app, chat["id"]


async def test_bootstrap_same_origin_and_csrf(app_context):
    client, _ = app_context
    assert (await client.get("/api/health")).json() == {"status": "ok"}
    assert (await client.get("/api/chats")).status_code == 401
    assert (await client.get("/api/local", headers={"Host": "example.net"})).status_code == 400
    assert (
        await client.get("/api/local", headers={"Sec-Fetch-Site": "same-site"})
    ).status_code == 403
    assert (
        await client.post(
            "/api/auth/send-code", headers={"Origin": "http://localhost:4173"}, json=LOGIN
        )
    ).status_code == 403
    assert (
        await client.post("/api/auth/send-code", headers={"X-TMB-Request": "0"}, json=LOGIN)
    ).status_code == 403
    page = await client.get("/api/auth/status")
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["x-content-type-options"] == "nosniff"
    invalid = await client.post("/api/auth/send-code", json={**LOGIN, "api_hash": "secret" * 20})
    assert invalid.status_code == 422
    assert "secret" not in invalid.text


@pytest.mark.parametrize("allowed_hosts", ["", "telega.example.test"])
async def test_health_accepts_loopback_without_a_session(tmp_path, monkeypatch, allowed_hosts):
    monkeypatch.setenv("TMB_ALLOWED_HOSTS", allowed_hosts)
    app = create_app(Config(data_dir=tmp_path))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client:
        health = await client.get("/api/health")
        assert health.status_code == 200 and health.json() == {"status": "ok"}
        denied = await client.get("/api/health", headers={"Host": "denied.example.test"})
        assert denied.status_code == 400


async def test_remote_host_from_dotenv(tmp_path, monkeypatch):
    monkeypatch.delenv("TMB_ALLOWED_HOSTS", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("TMB_ALLOWED_HOSTS=Telega.Example.Test\n", encoding="utf-8")
    app = create_app(Config(data_dir=tmp_path, _env_file=env_file))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://telega.example.test"
    ) as client:
        response = await client.get("/api/local", headers={"Origin": "https://telega.example.test"})
        assert response.status_code == 200
        assert "Secure" in response.headers["set-cookie"]
        denied = await client.get("/api/local", headers={"Origin": "http://telega.example.test"})
        assert denied.status_code == 403


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions")
@pytest.mark.parametrize("existing", [False, True])
async def test_telegram_session_permissions_before_open(app_context, monkeypatch, existing):
    client, app = app_context
    telegram = app.state.telegram
    path = telegram.session_path
    journal = path.with_name(path.name + "-journal")
    if existing:
        for file in (path, journal):
            file.touch()
            file.chmod(0o644)
    original = telegram.factory

    def check_permissions(*args, **kwargs):
        assert S_IMODE(path.parent.stat().st_mode) == 0o700
        assert S_IMODE(path.stat().st_mode) == 0o600
        if existing:
            assert S_IMODE(journal.stat().st_mode) == 0o600
        return original(*args, **kwargs)

    monkeypatch.setattr(telegram, "factory", check_permissions)
    await login(client)


async def test_unexpected_auth_error_does_not_expose_request_data(app_context, monkeypatch, caplog):
    client, app = app_context

    async def fail(phone, api_id, api_hash):
        raise RuntimeError(f"Private data: {phone} {api_hash}")

    monkeypatch.setattr(app.state.telegram, "send_code", fail)
    response = await client.post("/api/auth/send-code", json=LOGIN)
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert "Unexpected Telegram authentication error (RuntimeError)" in caplog.text
    assert LOGIN["api_hash"] not in caplog.text
    assert LOGIN["phone"] not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


async def test_auth_code_2fa_restart_logout(tmp_path):
    config = Config(data_dir=tmp_path)
    fake = FakeTelegram()
    fake.two_factor = True
    async with running(config, fake) as (client, app):
        result = await client.post("/api/auth/send-code", json=LOGIN)
        assert result.status_code == 200
        assert "never-in-api" not in result.text and LOGIN["api_hash"] not in result.text
        assert (
            await client.post("/api/auth/verify-code", json={"code": "wrong"})
        ).status_code == 400
        fake.sign_error = errors.PhoneCodeExpiredError(None)
        expired = await client.post("/api/auth/verify-code", json={"code": "12345"})
        assert "истёк" in expired.json()["detail"]
        fake.sign_error = None
        verified = await client.post("/api/auth/verify-code", json={"code": "12345"})
        assert verified.json()["state"] == "password"
        assert (
            await client.post("/api/auth/verify-password", json={"password": "wrong"})
        ).status_code == 400
        signed = await client.post("/api/auth/verify-password", json={"password": "valid-password"})
        assert signed.json()["account"]["username"] == "anna"
        state = app.state.telegram
        assert "valid-password" not in state.credentials_file.read_text()
        assert state.session_path.exists()

    async with running(config, FakeTelegram()) as (client, app):
        restored = await client.get("/api/auth/status")
        assert restored.json()["state"] == "authorized"
        assert app.state.telegram.client.catchups == 1
        assert (await client.post("/api/auth/logout")).status_code == 200
        assert not app.state.telegram.session_path.exists()
        assert (await client.get("/api/chats")).status_code == 401


async def test_environment_credentials(tmp_path):
    config = Config(data_dir=tmp_path, api_id=12, api_hash=SecretStr("b" * 32))
    async with running(config, FakeTelegram()) as (client, app):
        assert (await client.get("/api/auth/status")).json()["configured"] is True
        assert (
            await client.post("/api/auth/send-code", json={"phone": LOGIN["phone"]})
        ).status_code == 200
        assert (
            await client.post("/api/auth/verify-code", json={"code": "12345"})
        ).status_code == 200
        assert not app.state.telegram.credentials_file.exists()


async def test_chat_fetch_search_archive_and_network(app_context):
    client, app = app_context
    await login(client)
    picked = await select_chat(client)
    assert picked["chat_type"] == "channel"
    response = await client.get("/api/chats", params={"archived": True, "q": "ДОКУМЕНТЫ"})
    archived = response.json()["items"]
    assert archived[0]["forum"] and archived[0]["chat_type"] == "supergroup"
    assert (await client.get(f"/api/chats/{picked['id']}/avatar")).content == JPEG
    assert (
        await client.patch(f"/api/chats/{picked['id']}", json={"favorite": True})
    ).status_code == 200
    assert (await client.get("/api/chats?favorite=true")).json()["items"][0]["favorite"]
    fake = app.state.telegram.client
    fake.dialog_error = ConnectionError()
    assert (await client.post("/api/chats/refresh")).status_code == 503
    fake.dialog_error = errors.FloodWaitError(None, 19)
    response = await client.post("/api/chats/refresh")
    assert response.status_code == 429 and response.headers["retry-after"] == "19"
    assert (await client.get("/api/chats")).json()["items"]


async def test_chat_pages_order_by_indexed_media_count(indexed):
    client, _, indexed_chat_id = indexed
    favorite = await select_chat(client, name="Марина")
    assert (
        await client.patch(f"/api/chats/{favorite['id']}", json={"favorite": True})
    ).status_code == 200

    params = {"archived": False, "limit": 1}
    first = await client.get("/api/chats", params=params)
    assert first.status_code == 200
    first_page = first.json()
    assert first_page["items"][0]["id"] == indexed_chat_id
    assert first_page["items"][0]["media_count"] == 5

    second = await client.get("/api/chats", params={**params, "offset": first_page["next_offset"]})
    assert second.status_code == 200
    assert second.json()["items"][0]["id"] == favorite["id"]


@pytest.mark.parametrize(
    ("mime", "name", "attributes", "kind"),
    [
        (
            "video/mp4",
            "video.mp4",
            [types.DocumentAttributeVideo(5.5, 720, 1280, round_message=True)],
            "round_video",
        ),
        ("application/octet-stream", "clip.MKV", [], "video"),
        ("audio/ogg", "audio.ogg", [types.DocumentAttributeAudio(12, voice=True)], "voice"),
        ("audio/mpeg", "audio.mp3", [types.DocumentAttributeAudio(12)], "audio"),
        ("video/mp4", "animation.mp4", [types.DocumentAttributeAnimated()], "animation"),
        ("image/gif", "animation.gif", [], "animation"),
        ("application/pdf", "paper.PDF", [], "pdf"),
        ("application/octet-stream", "archive.7z", [], "archive"),
        ("application/octet-stream", "other.bin", [], "document"),
        ("image/png", "still.png", [types.DocumentAttributeImageSize(1920, 1080)], "photo"),
        (
            "image/webp",
            "sticker.webp",
            [types.DocumentAttributeSticker("", types.InputStickerSetEmpty())],
            "sticker",
        ),
    ],
)
def test_metadata_types(mime, name, attributes, kind):
    item = metadata(message(file_name=name, mime=mime, attrs=attributes))
    assert item["media_type"] == kind
    assert item["file_name"] == name
    assert item["file_size"] == len(BYTES)
    assert item["caption"] == item["message_text"] == "Летний сюжет"
    assert item["message_date"].endswith("+00:00")
    if not attributes:
        assert item["duration"] is None
    assert metadata(empty_message(3)) is None


def test_metadata_photo_and_topics():
    msg = message()
    msg.media = types.MessageMediaPhoto(
        photo=types.Photo(
            1,
            2,
            b"",
            DATE,
            [types.PhotoSize("m", 320, 180, 50), types.PhotoSize("x", 1280, 720, 100)],
            1,
        )
    )
    msg.reply_to = SimpleNamespace(forum_topic=True, reply_to_top_id=44, reply_to_msg_id=50)
    data = metadata(msg, forum=True)
    assert (data["width"], data["height"], data["file_size"], data["topic_id"]) == (
        1280,
        720,
        100,
        44,
    )
    assert data["thumbnail_available"]


async def test_combined_filters_null_order_and_pagination(indexed):
    client, app, chat = indexed
    route = f"/api/chats/{chat}/media"
    response = await client.get(route, params={"sort": "duration", "order": "asc", "limit": 2})
    assert response.status_code == 200, response.text
    page = response.json()
    assert [item["duration"] for item in page["items"]] == [35, 620]
    assert page["next_offset"] == 2 and page["total"] == 5
    page2 = (
        await client.get(route, params={"sort": "duration", "order": "asc", "offset": 2})
    ).json()
    assert page2["items"][-1]["duration"] is None
    assert page2["next_offset"] is None
    q = {
        "media_type": "video",
        "min_duration": 600,
        "q": "летний",
        "sender": "МАРИНА",
        "resolution": 1080,
    }
    filtered = (await client.get(route, params=q)).json()
    assert {item["message_id"] for item in filtered["items"]} == {7, 8}
    assert (
        await client.get(
            route, params={"resolution": 720, "orientation": "portrait", "aspect": "9:16"}
        )
    ).json()["total"] == 1
    assert (await client.get(route, params={"sort": "untrusted"})).status_code == 422
    assert (await client.get(route, params={"min_size": 10, "max_size": 1})).status_code == 422
    assert app.state.db.fts
    app.state.catalog_cache.clear()
    app.state.db.fts = False
    assert (await client.get(route, params=q)).json()["total"] == 2


async def test_incremental_edit_delete_and_no_duplicates(indexed):
    client, app, chat = indexed
    fake = app.state.telegram.client
    route = f"/api/chats/{chat}/media"
    assert (await client.get(route)).json()["total"] == 5
    fake.append(message(10, file_name="Новый файл.mp4"))
    completed = await index(client, chat, mode="incremental")
    assert completed["processed_messages"] == 1
    assert (await index(client, chat, mode="incremental"))["processed_messages"] == 0
    await app.state.indexer.on_message(
        SimpleNamespace(chat_id=CHANNEL_ID, message=message(7, body="Исправление"))
    )
    await app.state.indexer.on_delete(SimpleNamespace(chat_id=CHANNEL_ID, deleted_ids=[6]))
    assert (await client.get(route, params={"q": "исправление"})).json()["total"] == 1
    assert (await client.get(route)).json()["total"] == 5
    fake.history[CHANNEL_ID] = [item for item in fake.history[CHANNEL_ID] if item.id not in (6, 9)]
    await index(client, chat)
    assert (await client.get(route)).json()["total"] == 4
    read = (await client.get(f"/api/chats/{chat}")).json()
    assert read["media_count"] == 4 and read["history_complete"]


async def test_partial_period_and_limit(app_context):
    client, _ = app_context
    await login(client)
    chat = (await select_chat(client))["id"]
    assert (await index(client, chat, mode="latest", limit=2))["processed_messages"] == 2
    partial = (await client.get(f"/api/chats/{chat}/stats")).json()
    assert not partial["complete"]
    selected = await index(
        client,
        chat,
        mode="period",
        since=iso_date(DATE + timedelta(minutes=5)),
        until=iso_date(DATE + timedelta(minutes=7)),
    )
    assert selected["processed_messages"] == 2
    assert (await client.get(f"/api/chats/{chat}/media")).json()["total"] == 4


async def test_pause_resume_restart_and_floodwait(tmp_path):
    cfg = Config(data_dir=tmp_path)
    fake = FakeTelegram()
    fake.history[CHANNEL_ID] = [empty_message(i) for i in range(PAGE + 4, 0, -1)]
    fake.stop_at = 4
    fake.release = asyncio.Event()
    async with running(cfg, fake) as (client, app):
        await login(client)
        chat = (await select_chat(client))["id"]
        request = await client.post(f"/api/chats/{chat}/index", json={"mode": "full"})
        job_id = request.json()["id"]
        await asyncio.wait_for(fake.started.wait(), 3)
        response = await client.post(f"/api/indexing/{job_id}/pause")
        assert (
            response.json()["status"] == "paused" and response.json()["processed_messages"] == PAGE
        )
        fake.started.clear()
        assert (await client.post(f"/api/indexing/{job_id}/resume")).json()["status"] == "queued"
        await asyncio.wait_for(fake.started.wait(), 3)
    restored = FakeTelegram()
    restored.history[CHANNEL_ID] = fake.history[CHANNEL_ID]
    restored.scan_error = errors.FloodWaitError(None, 1)
    async with running(cfg, restored) as (client, _):
        assert (await client.get("/api/auth/status")).json()["state"] == "authorized"
        wait = await wait_for_job(client, job_id, "waiting")
        assert wait["retry_at"] is not None
        result = await wait_for_job(client, job_id)
        assert result["processed_messages"] == PAGE + 4
        assert [call[1] for call in restored.calls if call[0] == "scan"] == [5, 5]


@pytest.mark.parametrize(
    ("header", "size", "expected"),
    [
        (None, 50, (0, 49, False)),
        ("bytes=5-9", 50, (5, 9, True)),
        ("bytes=10-", 50, (10, 49, True)),
        ("bytes=-6", 50, (44, 49, True)),
        ("bytes=0-51", 50, (0, 49, True)),
        ("bytes=-200", 50, (0, 49, True)),
    ],
)
def test_range_parser(header, size, expected):
    assert read_range(header, size) == expected


@pytest.mark.parametrize("progress", [False, True])
async def test_network_retry_budget_resets_after_checkpoint(app_context, monkeypatch, progress):
    client, app = app_context
    await login(client)
    chat = (await select_chat(client))["id"]
    fake = app.state.telegram.client
    total = 4 * PAGE + 1
    fake.history[CHANNEL_ID] = [empty_message(i) for i in range(total, 0, -1)]
    iter_messages = fake.iter_messages
    mark = app.state.indexer.mark
    retries = []
    attempts = 0

    async def scan(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        count = 0
        async for item in iter_messages(*args, **kwargs):
            if attempts <= 4 and (not progress or count == PAGE):
                raise ConnectionError()
            yield item
            count += 1

    async def mark_without_delay(job_id, status, error=None, retry=None):
        if retry:
            retries.append(retry)
        await mark(job_id, status, error)

    monkeypatch.setattr(fake, "iter_messages", scan)
    monkeypatch.setattr(app.state.indexer, "mark", mark_without_delay)
    response = await client.post(f"/api/chats/{chat}/index", json={"mode": "full"})
    job = await wait_for_job(client, response.json()["id"], "done" if progress else "error")
    assert job["processed_messages"] == (total if progress else 0)
    assert retries == ([2, 2, 2, 2] if progress else [2, 4, 8])


async def test_stream_seek_cache_refresh_and_protected(indexed):
    client, app, chat = indexed
    items = (await client.get(f"/api/chats/{chat}/media")).json()["items"]
    item = next(item for item in items if item["message_id"] == 7)
    protected = next(item for item in items if item["protected"])
    assert (await client.get(f"/api/media/{protected['id']}/stream")).status_code == 403
    original = f"/api/media/{item['id']}"
    fake = app.state.telegram.client
    thumb = await client.get(f"{original}/thumbnail")
    assert thumb.content == JPEG
    assert (await client.get(f"{original}/thumbnail")).content == JPEG
    assert fake.thumbnails == 1
    fake.file_error = errors.FileReferenceExpiredError(None)
    start, end = BLOCK - 20, BLOCK + 15
    response = await client.get(f"{original}/stream", headers={"Range": f"bytes={start}-{end}"})
    assert response.status_code == 206, response.text
    assert response.headers["content-range"] == f"bytes {start}-{end}/{len(BYTES)}"
    assert response.headers["content-length"] == str(end - start + 1)
    assert response.content == BYTES[start : end + 1]
    assert fake.offsets == [0, 0, BLOCK]
    suffix = await client.get(f"{original}/stream", headers={"Range": "bytes=-16"})
    assert suffix.content == BYTES[-16:]
    assert fake.offsets == [0, 0, BLOCK]
    not_satisfiable = await client.get(f"{original}/stream", headers={"Range": "bytes=1-2,3-4"})
    assert not_satisfiable.status_code == 416
    assert not_satisfiable.headers["content-range"] == f"bytes */{len(BYTES)}"
    head = await client.head(f"{original}/stream", headers={"Range": "bytes=1-2"})
    assert head.status_code == 206 and not head.content
    assert (await client.post(f"{original}/save")).status_code == 200
    assert (await client.get(f"{original}")).json()["local"]
    assert (await client.get(f"/api/chats/{chat}/media?local=true")).json()["total"] == 1
    assert (await client.post("/api/cache/clear")).json()["cache_bytes"] == 0
    download = await client.get(f"{original}/download")
    assert download.content == BYTES and download.headers["content-disposition"].startswith(
        "attachment"
    )
    assert (
        await client.get(f"{original}/download", headers={"Range": "bytes=3-7"})
    ).content == BYTES[3:8]
    assert fake.offsets == [0, 0, BLOCK]


async def test_local_copy_is_saved_once_and_removed_with_ocr(indexed):
    client, app, chat_id = indexed
    items = (await client.get(f"/api/chats/{chat_id}/media")).json()["items"]
    media_id = next(item["id"] for item in items if item["message_id"] == 7)
    route = f"/api/media/{media_id}"
    await app.state.cache.configure(0)
    results = await asyncio.gather(
        client.post(f"{route}/save"), client.post(f"{route}/save")
    )
    assert [response.status_code for response in results] == [200, 200]
    assert app.state.telegram.client.offsets == [0, BLOCK]
    async with app.state.db.sessions.begin() as session:
        item = await session.get(Media, media_id)
        key = item.local_file_path
        session.add(LocalAnalysis(media_id=media_id, file_key=key, kind="photo", recognized_text="OCR"))
    path = app.state.cache.root / "downloads" / key
    assert path.is_file()
    assert (await client.get("/api/settings")).json()["downloads_bytes"] == len(BYTES)
    for _ in range(2):
        assert (await client.delete(f"{route}/save")).status_code == 200
    assert not path.exists()
    async with app.state.db.sessions() as session:
        assert (await session.get(Media, media_id)).local_file_path is None
        assert await session.get(LocalAnalysis, media_id) is None
    assert (await client.get("/api/settings")).json()["downloads_bytes"] == 0
    assert not (await client.get(route)).json()["local"]


async def test_startup_removes_only_unreferenced_downloads(tmp_path):
    config = Config(data_dir=tmp_path)
    downloads = tmp_path / "downloads"
    kept = set()
    async with running(config, FakeTelegram()) as (_, app):
        async with app.state.db.sessions.begin() as session:
            for telegram_user in (101, 102):
                account = Account(telegram_user_id=telegram_user)
                session.add(account)
                await session.flush()
                chat = Chat(
                    account_id=account.id,
                    telegram_chat_id=77,
                    title="Архив",
                    chat_type="private",
                    available=False,
                )
                session.add(chat)
                await session.flush()
                item = Media(
                    account_id=account.id,
                    chat_id=chat.id,
                    message_id=1,
                    media_type="video",
                    message_date=iso_date(DATE),
                    telegram_document_id=9,
                    is_deleted=True,
                )
                session.add(item)
                await session.flush()
                item.local_file_path = app.state.files.cache_key(item)
                kept.add(item.local_file_path)
    for name in kept | {"1-99-9", "abandoned.tmp", "tmp-old-upload", ".1-99-9.abort.deleted"}:
        (downloads / name).write_bytes(b"test download")

    async with running(config, FakeTelegram()):
        assert {path.name for path in downloads.iterdir()} == kept
        for name in kept:
            assert (downloads / name).read_bytes() == b"test download"


async def test_stream_reads_ahead_one_block_and_cancels_on_close(indexed, monkeypatch):
    client, app, chat_id = indexed
    items = (await client.get(f"/api/chats/{chat_id}/media")).json()["items"]
    media_id = next(item["id"] for item in items if item["message_id"] == 7)
    files = app.state.files
    started = asyncio.Event()
    cancelled = asyncio.Event()
    offsets = []

    async def delayed_block(client, message, item, chat, offset):
        offsets.append(offset)
        if offset == BLOCK:
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
        return BYTES[offset : offset + BLOCK], message

    monkeypatch.setattr(files, "block", delayed_block)
    async with app.state.db.sessions() as session:
        item, chat = await owned_media(session, app.state.telegram.account.id, media_id)
    response = await files.response(item, chat, f"bytes=0-{BLOCK + 9}", False, False)
    try:
        assert await anext(response.body_iterator) == BYTES[:BLOCK]
        await asyncio.wait_for(started.wait(), 1)
        assert offsets == [0, BLOCK]
    finally:
        await response.body_iterator.aclose()
    assert cancelled.is_set()


@pytest.mark.parametrize(
    ("spec_version", "disconnect_at"),
    [("2.3", "http.response.body"), ("2.4", "http.response.body"), ("2.4", "http.response.start")],
)
async def test_stream_disconnect_releases_prefetch_slot(
    indexed, monkeypatch, spec_version, disconnect_at
):
    client, app, chat_id = indexed
    items = (await client.get(f"/api/chats/{chat_id}/media")).json()["items"]
    media_id = next(item["id"] for item in items if item["message_id"] == 7)
    files = app.state.files
    fake = app.state.telegram.client
    original_download = fake.iter_download
    entered = asyncio.Event()
    closed = asyncio.Event()
    disconnected = asyncio.Event()
    prefetch_task = None

    @asynccontextmanager
    async def slow_download(media, *, offset, **kwargs):
        nonlocal prefetch_task
        if offset == BLOCK:
            async def chunks():
                nonlocal prefetch_task
                prefetch_task = asyncio.current_task()
                entered.set()
                await asyncio.Future()
                yield b""

            try:
                yield chunks()
            finally:
                closed.set()
        else:
            async with original_download(media, offset=offset, **kwargs) as download:
                yield download

    monkeypatch.setattr(fake, "iter_download", slow_download)
    request = client.build_request(
        "GET", f"/api/media/{media_id}/stream", headers={"Range": f"bytes=0-{BLOCK + 9}"}
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "http_version": "1.1",
        "method": request.method,
        "scheme": request.url.scheme,
        "path": request.url.path,
        "query_string": request.url.query,
        "headers": [(name.lower(), value) for name, value in request.headers.raw],
    }
    request_read = False

    async def receive():
        nonlocal request_read
        if not request_read:
            request_read = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == disconnect_at and not disconnected.is_set():
            await entered.wait()
            disconnected.set()
            if spec_version == "2.4":
                raise OSError("test connection closed")

    try:
        async with asyncio.timeout(3):
            if spec_version == "2.4":
                with pytest.raises(OSError, match="test connection closed"):
                    await app(scope, receive, send)
            else:
                await app(scope, receive, send)
            assert disconnected.is_set()
            assert closed.is_set()
            async with AsyncExitStack() as stack:
                for _ in range(4):
                    await stack.enter_async_context(files.transfers)
    finally:
        if prefetch_task is not None and not prefetch_task.done():
            prefetch_task.cancel()
            await asyncio.gather(prefetch_task, return_exceptions=True)


@pytest.mark.parametrize("protected", [False, True])
async def test_stream_revalidates_attachment_before_using_cached_blocks(indexed, protected):
    client, app, chat_id = indexed
    items = (await client.get(f"/api/chats/{chat_id}/media")).json()["items"]
    media_id = next(item["id"] for item in items if item["message_id"] == 7)
    route = f"/api/media/{media_id}/stream"
    headers = {"Range": "bytes=0-12"}
    first = await client.get(route, headers=headers)
    assert first.status_code == 206 and first.content == BYTES[:13]
    files = app.state.files
    async with app.state.db.sessions() as session:
        item, _ = await owned_media(session, app.state.telegram.account.id, media_id)
    key = f"file-{files.cache_key(item)}-0.bin"
    assert await files.cache.get("chunks", key) == BYTES[:BLOCK]
    fake = app.state.telegram.client
    reads = fake.reads
    changed = message(7, protected=protected)
    if not protected:
        changed.document.id += 1
    fake.history[CHANNEL_ID] = [
        changed if item.id == changed.id else item for item in fake.history[CHANNEL_ID]
    ]
    rejected = await client.get(route, headers=headers)
    assert rejected.status_code == (403 if protected else 409)
    assert "content-range" not in rejected.headers
    assert rejected.content != BYTES[:13]
    assert fake.reads == reads + 1
    assert fake.offsets == [0]


async def test_accounts_are_isolated_and_unavailable_chat(indexed):
    client, app, chat_id = indexed
    db = app.state.db
    account_id = app.state.telegram.account.id
    async with db.sessions.begin() as session:
        account = Account(telegram_user_id=102)
        session.add(account)
        await session.flush()
        chat = Chat(
            account_id=account.id, telegram_chat_id=77, title="Другой аккаунт", chat_type="private"
        )
        session.add(chat)
        await session.flush()
        item = Media(
            account_id=account.id,
            chat_id=chat.id,
            message_id=1,
            media_type="video",
            message_date=iso_date(DATE),
            telegram_document_id=9,
        )
        session.add(item)
        await session.flush()
    assert (await client.get(f"/api/chats/{chat.id}/media")).status_code == 404
    assert (await client.get(f"/api/media/{item.id}")).status_code == 404
    for suffix in ("thumbnail", "stream", "download", "message-link"):
        assert (await client.get(f"/api/media/{item.id}/{suffix}")).status_code == 404
    async with db.sessions.begin() as session:
        target = await session.scalar(
            select(Chat).where(Chat.id == chat_id, Chat.account_id == account_id)
        )
        target.available = False
    assert (await client.get(f"/api/chats/{chat_id}")).status_code == 404
    assert (await client.get("/api/stats")).json()["total"] == 0


async def test_export_stats_presets_and_terminal_event(indexed):
    client, _, chat = indexed
    route = f"/api/chats/{chat}"
    response = await client.get(
        f"{route}/export", params={"format": "json", "media_type": "video", "sort": "date"}
    )
    assert response.status_code == 200
    assert len(response.json()) == 4 and response.json()[0]["message_link"].startswith(
        "https://t.me/"
    )
    assert next(row for row in response.json() if row["message_id"] == 8)["caption"] is None
    assert response.json()[0]["message_link"] == "https://t.me/c/303/8"
    csv_output = await client.get(f"{route}/export?format=csv&media_type=pdf")
    rows = list(csv.DictReader(io.StringIO(csv_output.content.decode("utf-8-sig"))))
    assert rows[0]["file_name"] == "'=1+1.pdf"
    excel = await client.get(f"{route}/export?format=xlsx&media_type=pdf")
    assert excel.status_code == 200, excel.text
    workbook = load_workbook(io.BytesIO(excel.content), read_only=True)
    assert list(workbook.active.values)[1][3] == "'=1+1.pdf"
    workbook.close()
    stats = (await client.get(f"{route}/stats")).json()
    assert stats["total"] == 5 and stats["longest"]["value"] == 620 and stats["complete"]
    stored = await client.post(
        "/api/presets", json={"name": "Длинные", "filters": {"min_duration": 600}}
    )
    assert stored.status_code == 200
    assert (await client.get("/api/presets")).json()[0]["filters_json"]["min_duration"] == 600
    assert (await client.delete(f"/api/presets/{stored.json()['id']}")).status_code == 200
    job = (await client.get(route)).json()["job"]
    events = await client.get(f"/api/indexing/{job['id']}/events")
    data = json.loads(events.text.splitlines()[0][6:])
    assert data["status"] == "done" and events.headers["content-type"].startswith(
        "text/event-stream"
    )


async def test_cache_lru(tmp_path):
    config = Config(data_dir=tmp_path)
    config.prepare()
    cache = DiskCache(tmp_path, 6)
    await cache.put("thumbnails", "one", b"123")
    await cache.put("chunks", "two", b"456")
    assert await cache.get("thumbnails", "one") == b"123"
    await cache.put("chunks", "three", b"789")
    assert await cache.get("chunks", "two") is None
    assert DiskCache(tmp_path, 6).size == 6
    await cache.configure(0)
    assert cache.size == 0 and await cache.get("thumbnails", "one") is None


async def test_cache_write_yields_to_the_event_loop(tmp_path, monkeypatch):
    Config(data_dir=tmp_path).prepare()
    cache = DiskCache(tmp_path, BLOCK)
    started = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    write_bytes = type(tmp_path).write_bytes

    def slow_write(path, data):
        loop.call_soon_threadsafe(started.set)
        release.wait(2)
        return write_bytes(path, data)

    monkeypatch.setattr(type(tmp_path), "write_bytes", slow_write)
    put = asyncio.create_task(cache.put("chunks", "block", bytes(BLOCK)))
    try:
        await asyncio.wait_for(started.wait(), 3)
        assert not put.done()
    finally:
        release.set()
        await put
    assert cache.size == BLOCK


async def test_forum_topics_and_chat_scoping(app_context):
    client, _ = app_context
    await login(client)
    forum = await select_chat(client, "Документы проекта")
    reply = await client.get(f"/api/chats/{forum['id']}/topics", params={"q": "Рел"})
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"items": [{"id": 16, "title": "Релизы"}], "next": None}


async def test_revoked_session_blocks_access(indexed):
    client, app, chat = indexed
    fake = app.state.telegram.client
    fake.dialog_error = errors.SessionRevokedError(None)
    reply = await client.post("/api/chats/refresh")
    assert reply.status_code == 401
    assert (await client.get(f"/api/chats/{chat}/media")).status_code == 401
    assert not app.state.telegram.session_path.exists()


async def test_cancel_running_index_does_not_complete(app_context):
    client, app = app_context
    await login(client)
    chat = await select_chat(client)
    fake = app.state.telegram.client
    fake.stop_at = 9
    fake.release = asyncio.Event()
    started = await client.post(f"/api/chats/{chat['id']}/index", json={})
    job_id = started.json()["id"]
    await asyncio.wait_for(fake.started.wait(), timeout=3)
    response = await client.post(f"/api/indexing/{job_id}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled" and response.json()["processed_messages"] == 0
    assert (await client.post(f"/api/indexing/{job_id}/resume")).status_code == 409
    assert (await client.get(f"/api/chats/{chat['id']}")).json()["history_complete"] is False


async def test_library_search_and_duplicate_visibility(indexed):
    client, app, chat_id = indexed
    account = app.state.telegram.account
    archive = await select_chat(client, "Документы проекта")
    async with app.state.db.sessions.begin() as session:
        source = await session.scalar(
            select(Media).where(
                Media.chat_id == chat_id,
                Media.message_id == 7,
            )
        )
        other = Account(telegram_user_id=582)
        session.add(other)
        await session.flush()
        foreign = Chat(
            account_id=other.id,
            telegram_chat_id=52,
            chat_type="private",
            title="Другой аккаунт",
        )
        hidden = Chat(
            account_id=account.id,
            telegram_chat_id=53,
            chat_type="private",
            title="Недоступный",
            available=False,
        )
        session.add_all([foreign, hidden])
        await session.flush()

        def attachment(target_id, owner, message_id, title, **changes):
            return Media(
                **{
                    "chat_id": target_id,
                    "account_id": owner,
                    "message_id": message_id,
                    "file_name": title,
                    "file_size": source.file_size,
                    "media_type": "video",
                    "telegram_document_id": source.telegram_document_id,
                    "message_date": iso_date(DATE),
                    **changes,
                }
            )

        photo = attachment(archive["id"], account.id, 14, None, media_type="photo", extension="jpg")
        external = attachment(foreign.id, other.id, 15, "Летний секрет.mp4")
        session.add_all(
            [
                attachment(archive["id"], account.id, 11, "Копия в архиве.mp4"),
                attachment(
                    archive["id"], account.id, 12, source.file_name, telegram_document_id=3077
                ),
                attachment(hidden.id, account.id, 13, "Летний закрытый.mp4"),
                photo,
                external,
                attachment(archive["id"], account.id, 16, "Удалённый.mp4", is_deleted=True),
                attachment(archive["id"], account.id, 17, "Без ID.mp4", telegram_document_id=None),
                attachment(
                    archive["id"], account.id, 18, "Второй без ID.mp4", telegram_document_id=None
                ),
            ]
        )
        await session.flush()
        external_id = external.id
        photo_id = photo.id
        source_id = source.id

    results = (await client.get("/api/media", params={"q": "летний"})).json()["items"]
    assert {item["chat_id"] for item in results} == {chat_id, archive["id"]}
    assert {item["chat_title"] for item in results} == {"Общий архив", "Документы проекта"}

    result = await client.get("/api/media?duplicates=true&limit=1")
    assert result.status_code == 200, result.text
    first = result.json()
    assert first["total"] == 1 and first["next_offset"] is None
    assert first["items"][0]["duplicate_count"] == 2
    filtered = (await client.get("/api/media?duplicates=true&q=архиве")).json()
    assert filtered["total"] == 1 and filtered["items"][0]["duplicate_count"] == 2
    assert filtered["items"][0]["message_id"] == 11
    unfiltered = (await client.get("/api/media")).json()
    for page in (unfiltered, (await client.get(f"/api/chats/{chat_id}/media")).json()):
        durations = [item["duration"] for item in page["items"]]
        assert durations == sorted(durations, key=lambda value: (value is None, -(value or 0)))
        assert durations[0] is not None and durations[-1] is None
    assert unfiltered["total"] == 9
    assert {item["message_id"] for item in unfiltered["items"]} == {5, 6, 7, 8, 9, 12, 14, 17, 18}
    assert (
        next(item for item in unfiltered["items"] if item["message_id"] == 7)["duplicate_count"]
        == 2
    )
    oldest = (await client.get("/api/media?duplicates=true&sort=date&order=asc")).json()
    assert [item["message_id"] for item in oldest["items"]] == [11]
    library_first = (await client.get("/api/media?limit=5")).json()
    library_second = (await client.get("/api/media?limit=5&offset=5")).json()
    assert library_first["next_offset"] == 5 and library_second["next_offset"] is None
    assert [item["id"] for item in library_first["items"] + library_second["items"]] == [
        item["id"] for item in unfiltered["items"]
    ]

    copies = (await client.get(f"/api/media?duplicate_of={source_id}")).json()
    assert {item["message_id"] for item in copies["items"]} == {7, 11}
    assert (await client.get(f"/api/media?duplicate_of={photo_id}")).json()["total"] == 0
    assert (await client.get(f"/api/media?duplicate_of={external_id}")).status_code == 404
    assert not app.state.telegram.client.offsets


async def test_local_ocr_search_and_attachment_scope(indexed, monkeypatch):
    client, app, chat_id = indexed
    db = app.state.db
    account_id = app.state.telegram.account.id
    dates = iso_date(DATE)
    root = app.state.cache.root / "downloads"
    async with db.sessions.begin() as session:

        def picture(message_id, protected=False):
            return Media(
                account_id=account_id,
                chat_id=chat_id,
                message_id=message_id,
                media_type="photo",
                telegram_document_id=message_id + 10_000,
                file_name=f"photo-{message_id}.png",
                message_date=dates,
                protected=protected,
            )

        first, second, unrelated, no_copy, protected = (
            picture(200),
            picture(201),
            picture(202),
            picture(203),
            picture(204, True),
        )
        session.add_all([first, second, unrelated, no_copy, protected])
        await session.flush()
        ids = [item.id for item in (first, second, unrelated, no_copy, protected)]
        for item in (first, second, unrelated, protected):
            key = app.state.files.cache_key(item)
            item.local_file_path = key
            (root / key).write_bytes(b"local fixture")

    async def inspect(path, kind):
        return "Номер счета ZK42"

    monkeypatch.setattr(app.state.analyzer, "inspect", inspect)
    assert (await client.post(f"/api/media/{ids[3]}/analysis")).status_code == 409
    assert (await client.post(f"/api/media/{ids[4]}/analysis")).status_code == 403
    for expected in ids[:3]:
        response = await client.post("/api/media/analysis/next")
        assert response.status_code == 200, response.text
        assert response.json() == {"next": expected, "error": None}
    assert (await client.post("/api/media/analysis/next")).json() == {"next": None}

    analysis = (await client.get(f"/api/media/{ids[0]}/analysis")).json()
    assert analysis["processed"] and "ZK42" in analysis["recognized_text"]
    found = await client.get("/api/media", params={"q": "СЧЕТА zk42", "recognized_only": True})
    assert found.status_code == 200, found.text
    assert found.json()["total"] == 3
    assert (await client.get(f"/api/chats/{chat_id}/media?q=zk42")).json()["total"] == 3
    async with db.sessions.begin() as session:
        changed = await session.get(Media, ids[1])
        changed.local_file_path = None
    assert (await client.get("/api/media?q=zk42")).json()["total"] == 2
    assert not app.state.telegram.client.offsets


async def test_preview_similarity_without_originals(indexed, monkeypatch):
    client, app, chat_id = indexed
    db = app.state.db
    fake = app.state.telegram.client
    media = {
        item["message_id"]: item
        for item in (await client.get(f"/api/chats/{chat_id}/media")).json()["items"]
    }
    media_id = media[7]["id"]
    assert not media[7]["local"]
    async with db.sessions() as session:
        row = await session.get(Media, media_id)
        await app.state.cache.put(
            "thumbnails", f"thumb-{app.state.files.cache_key(row)}.img", JPEG + bytes([7])
        )

    requested = []

    async def download_media(message, *, file, thumb):
        assert thumb is not None and file is bytes
        requested.append(message.id)
        return JPEG + bytes([message.id])

    async def sample(path):
        return ["f" * 32 if path.read_bytes()[-1] == 5 else "0" * 32]

    monkeypatch.setattr(fake, "download_media", download_media)
    monkeypatch.setattr("app.local_analysis.sample", sample)
    assert (await client.post(f"/api/media/{media[8]['id']}/preview-analysis")).status_code == 403
    assert (await client.post(f"/api/media/{media_id}/preview-analysis")).json() == {
        "indexed": True
    }
    assert not requested and not fake.reads
    for _ in range(2):
        response = await client.post("/api/media/preview-analysis/next")
        assert response.status_code == 200 and not response.json()["skipped"], response.text
    assert (await client.post("/api/media/preview-analysis/next")).json() == {"next": None}
    assert set(requested) == {5, 6}
    response = await client.get(f"/api/media?similar_to={media_id}")
    assert response.status_code == 200, response.text
    assert [(value["id"], value["similarity"]) for value in response.json()["items"]] == [
        (media[6]["id"], 100)
    ]
    async with db.sessions.begin() as session:
        changed = await session.get(Media, media[6]["id"])
        changed.telegram_document_id += 10_000
    assert (await client.get(f"/api/media?similar_to={media_id}")).json()["total"] == 0
    assert not fake.offsets
    assert not list((app.state.cache.root / "downloads").iterdir())


def test_photo_thumbnail_never_uses_largest_size():
    preview = types.PhotoSize("m", 320, 180, 300)
    largest = types.PhotoSize("x", 1280, 720, 1000)
    equivalent = types.PhotoSizeProgressive("y", 720, 1280, [700, 1200])
    oversized = types.PhotoSizeProgressive("l", 640, 480, [800, 2 * 1024 * 1024])
    photo = SimpleNamespace(sizes=[largest, preview, equivalent, oversized])
    assert select_thumbnail(SimpleNamespace(document=None, photo=photo)) is preview
    photo.sizes = [largest, equivalent]
    assert select_thumbnail(SimpleNamespace(document=None, photo=photo)) is None


async def test_bulk_index_queue_survives_restart(tmp_path):
    config = Config(data_dir=tmp_path)
    fake = FakeTelegram()
    fake.history[CHANNEL_ID] = [empty_message(i) for i in range(PAGE + 4, 0, -1)]
    fake.stop_at = 4
    fake.release = asyncio.Event()
    async with running(config, fake) as (client, _):
        await login(client)
        start = await client.post("/api/indexing/queue")
        assert start.status_code == 200, start.text
        assert start.json() == {"queued": 4}
        await asyncio.wait_for(fake.started.wait(), 3)
        before = (await client.get("/api/indexing/queue")).json()
        assert before["total"] == 4 and before["complete"] == 0
        assert before["statuses"] == {"queued": 3, "running": 1}
        assert before["current"]["title"] == "Общий архив"
        assert before["current"]["processed_messages"] == PAGE
        assert (await client.post("/api/indexing/queue")).json() == {"queued": 0}
        assert len([call for call in fake.calls if call[0] == "scan"]) == 1
    restored = FakeTelegram()
    restored.history[CHANNEL_ID] = fake.history[CHANNEL_ID]
    async with running(config, restored) as (client, _):
        assert (await client.get("/api/auth/status")).json()["state"] == "authorized"
        resumed = await wait_for_job(client, before["current"]["id"])
        assert resumed["processed_messages"] == PAGE + 4
        for _ in range(100):
            status = (await client.get("/api/indexing/queue")).json()
            if status["complete"] == 4:
                break
            await asyncio.sleep(0.025)
        assert status["complete"] == 4 and status["current"] is None
        assert status["statuses"] == {"done": 4}
        assert [call[1] for call in restored.calls if call[0] == "scan"] == [5, 0, 0, 0]
        assert (await client.post("/api/indexing/queue")).json() == {"queued": 0}
        chats = (await client.get("/api/chats?archived=true")).json()["items"]
        assert len(chats) == 1 and chats[0]["history_complete"]
        assert not restored.offsets


async def test_bulk_queue_finishes_history_after_running_partial_job(app_context):
    client, app = app_context
    await login(client)
    chat = await select_chat(client)
    fake = app.state.telegram.client
    fake.stop_at = 9
    fake.release = asyncio.Event()
    job = (
        await client.post(
            f"/api/chats/{chat['id']}/index",
            json={"mode": "latest", "limit": 1},
        )
    ).json()
    await asyncio.wait_for(fake.started.wait(), 3)
    assert (await client.post("/api/indexing/queue")).json() == {"queued": 4}
    assert (await client.post("/api/indexing/queue")).json() == {"queued": 0}
    fake.release.set()
    await wait_for_job(client, job["id"])
    for _ in range(100):
        status = (await client.get("/api/indexing/queue")).json()
        if status["complete"] == 4:
            break
        await asyncio.sleep(0.025)
    assert status["complete"] == 4
    chat_state = (await client.get(f"/api/chats/{chat['id']}")).json()
    assert chat_state["history_complete"]
    assert chat_state["job"]["mode"] == "full"


async def test_bulk_queue_indexes_previews_after_chats_and_resumes(tmp_path, monkeypatch):
    config = Config(data_dir=tmp_path)
    fake = FakeTelegram()
    fake.stop_at = 9
    fake.release = asyncio.Event()
    second_requested = asyncio.Event()
    release_thumbnail = asyncio.Event()
    original_download = fake.download_media

    async def download_preview(message, *, file, thumb):
        assert thumb is not None and file is bytes
        if fake.thumbnails == 1:
            second_requested.set()
            await release_thumbnail.wait()
        return await original_download(message, file=file, thumb=thumb)

    async def sample(path):
        return ["0" * 32]

    monkeypatch.setattr(fake, "download_media", download_preview)
    monkeypatch.setattr("app.local_analysis.sample", sample)

    async with running(config, fake) as (client, app):
        result = await login(client)
        account_id = result["account"]["id"]
        queued = await client.post("/api/indexing/queue", json={"include_previews": True})
        assert queued.json() == {"queued": 4, "previews_queued": True}
        await asyncio.wait_for(fake.started.wait(), 3)
        preview_status = (await client.get("/api/media/preview-analysis/queue")).json()
        assert preview_status["status"] == "queued"
        assert fake.thumbnails == 0
        fake.release.set()
        await asyncio.wait_for(second_requested.wait(), 5)
        state = await app.state.preview_queue.state(account_id)
        assert state.status == "running" and state.indexed == 1 and state.pending_media_id
        assert (await client.get("/api/indexing/queue")).json()["complete"] == 4
        assert not fake.offsets

    restored = FakeTelegram()
    async with running(config, restored) as (client, app):
        assert (await client.get("/api/auth/status")).json()["state"] == "authorized"
        for _ in range(150):
            preview_status = (await client.get("/api/media/preview-analysis/queue")).json()
            if preview_status["status"] == "done":
                break
            await asyncio.sleep(0.025)
        assert preview_status["status"] == "done"
        assert preview_status["indexed"] == 3 and preview_status["failed"] == 0
        assert restored.thumbnails == 2
        assert not restored.offsets
        assert not list((app.state.cache.root / "downloads").iterdir())


async def test_global_indexing_controls_persist_pause_and_stop(tmp_path):
    config = Config(data_dir=tmp_path)
    fake = FakeTelegram()
    from app.db import Job

    fake.history[CHANNEL_ID] = [
        message(PAGE + 4),
        *(empty_message(i) for i in range(PAGE + 3, 0, -1)),
    ]
    fake.stop_at = 4
    fake.release = asyncio.Event()
    async with running(config, fake) as (client, app):
        await login(client)
        await client.post("/api/indexing/queue", json={"include_previews": True})
        await asyncio.wait_for(fake.started.wait(), 3)
        current = (await client.get("/api/indexing/queue")).json()["current"]
        assert current["processed_messages"] == PAGE
        async with app.state.db.sessions.begin() as session:
            other = Account(telegram_user_id=582)
            session.add(other)
            await session.flush()
            hidden = Chat(
                account_id=other.id, telegram_chat_id=707, title="Другой аккаунт", chat_type="group"
            )
            session.add(hidden)
            await session.flush()
            foreign = Job(chat_id=hidden.id, status="queued", mode="full", options={"mode": "full"})
            session.add(foreign)
            await session.flush()
            foreign_job_id = foreign.id
        pause = await client.post("/api/indexing/queue/pause")
        assert pause.json() == {"chats": 4, "previews": True}
        assert not app.state.indexer.tasks and not app.state.preview_queue.tasks
        assert (await client.get("/api/indexing/queue")).json()["statuses"] == {"paused": 4}
        assert (await client.get("/api/media/preview-analysis/queue")).json()["status"] == "paused"
        assert (await client.get("/api/media")).json()["total"] == 1

    restored = FakeTelegram()
    restored.history[CHANNEL_ID] = fake.history[CHANNEL_ID]
    restored.stop_at = 4
    restored.release = asyncio.Event()
    async with running(config, restored) as (client, app):
        assert (await client.get("/api/auth/status")).json()["state"] == "authorized"
        assert (await client.get("/api/indexing/queue")).json()["statuses"] == {"paused": 4}
        assert not app.state.indexer.tasks and not app.state.preview_queue.tasks
        resume = await client.post("/api/indexing/queue/resume")
        assert resume.json() == {"chats": 4, "previews": True}
        await asyncio.wait_for(restored.started.wait(), 3)
        assert [call[1] for call in restored.calls if call[0] == "scan"] == [5]
        stop = await client.post("/api/indexing/queue/cancel")
        assert stop.json() == {"chats": 4, "previews": True}
        assert (await client.get("/api/indexing/queue")).json()["statuses"] == {"cancelled": 4}
        assert (await client.get("/api/media/preview-analysis/queue")).json()[
            "status"
        ] == "cancelled"
        assert (await client.get("/api/media")).json()["total"] == 1
        assert (await client.post("/api/indexing/queue/resume")).json() == {
            "chats": 0,
            "previews": False,
        }
        async with app.state.db.sessions() as session:
            assert (await session.get(Job, foreign_job_id)).status == "queued"


async def test_catalog_cache_reuses_pages_and_invalidates_relevant_changes(indexed, monkeypatch):
    client, app, chat_id = indexed
    from app import catalog

    original = catalog.page_media
    calls = []

    async def counted(*args, **kwargs):
        calls.append(True)
        return await original(*args, **kwargs)

    monkeypatch.setattr(catalog, "page_media", counted)
    first, repeated = await asyncio.gather(
        client.get("/api/media?limit=2"), client.get("/api/media?limit=2")
    )
    assert first.json() == repeated.json() and len(calls) == 1
    assert first.headers["cache-control"] == "no-store"
    assert (await client.get(f"/api/chats/{chat_id}/media?limit=2")).status_code == 200
    assert (await client.get("/api/media?limit=2&offset=2")).status_code == 200
    assert len(calls) == 3
    assert (await client.post("/api/chats/refresh")).status_code == 200
    assert (await client.get("/api/media?limit=2")).json() == first.json()
    assert len(calls) == 3

    db = app.state.db
    async with db.sessions.begin() as session:
        chat = await session.get(Chat, chat_id)
        chat.media_count += 1
        seed = await session.scalar(
            select(Media).where(
                Media.chat_id == chat_id,
                Media.message_id == 7,
            )
        )
        near = await session.scalar(
            select(Media).where(
                Media.chat_id == chat_id,
                Media.message_id == 6,
            )
        )
    assert (await client.get("/api/media?limit=2")).json() == first.json() and len(calls) == 3

    async with db.sessions.begin() as session:
        chat = await session.get(Chat, chat_id)
        chat.title = "Переименован"
        target = await session.get(Media, seed.id)
        target.local_file_path = "fixture"
    updated = (await client.get("/api/media?limit=2")).json()
    assert updated["items"][0]["chat_title"] == "Переименован" and len(calls) == 4

    route = "/api/media?q=uniqueocr"
    assert (await client.get(route)).json()["total"] == 0
    async with db.sessions.begin() as session:
        session.add(
            LocalAnalysis(
                media_id=seed.id,
                file_key="fixture",
                kind="photo",
                recognized_text="uniqueocr",
            )
        )
    assert (await client.get(route)).json()["total"] == 1
    assert (await client.get("/api/media?limit=2")).json() == updated and len(calls) == 6

    async with db.sessions.begin() as session:
        session.add_all(
            PreviewAnalysis(
                media_id=item.id,
                file_id=item.telegram_document_id,
                kind="video",
                fingerprint=json.dumps(["0" * 32]),
            )
            for item in (seed, near)
        )
    route = f"/api/media?similar_to={seed.id}"
    assert (await client.get(route)).json()["total"] == 1
    async with db.sessions.begin() as session:
        preview = await session.get(PreviewAnalysis, near.id)
        preview.fingerprint = json.dumps(["f" * 32])
    assert (await client.get(route)).json()["total"] == 0
    assert (await client.get("/api/media?limit=2")).json() == updated and len(calls) == 8

    async with db.sessions.begin() as session:
        chat = await session.get(Chat, chat_id)
        chat.available = False
    assert (await client.get("/api/media?limit=2")).json()["total"] == 0
    assert (await client.get(f"/api/chats/{chat_id}/media?limit=2")).status_code == 404
    assert len(calls) == 9
    assert (await client.post("/api/cache/clear")).status_code == 200
    assert not app.state.catalog_cache.entries
    await client.get("/api/media?limit=2")
    assert app.state.catalog_cache.entries
    assert (await client.post("/api/auth/logout")).status_code == 200
    assert not app.state.catalog_cache.entries
