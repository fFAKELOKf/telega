import asyncio
import json
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert
from starlette.responses import Response, StreamingResponse

from . import catalog
from .chats import message_link, owned_chat
from .db import Chat, Job, Media, Preset, Setting, fields
from .files import owned_media
from .indexing import OPEN, IndexRequest, job_info

api = APIRouter(prefix="/api")


class QueueRequest(BaseModel):
    include_previews: bool = False


class Login(BaseModel):
    phone: SecretStr = Field(min_length=5, max_length=40)
    api_id: int | None = Field(None, gt=0, le=2**31 - 1)
    api_hash: SecretStr | None = Field(None, max_length=32)


class Code(BaseModel):
    code: SecretStr = Field(min_length=1, max_length=20)


class Password(BaseModel):
    password: SecretStr = Field(min_length=1, max_length=1024)


class Favorite(BaseModel):
    favorite: bool


class SettingsPatch(BaseModel):
    cache_mb: int = Field(ge=0, le=8192)


class PresetRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    filters: catalog.Filters


def authorized(request: Request):
    return request.app.state.telegram.authorized()[0]


@api.get("/health")
async def health():
    return {"status": "ok"}


async def restore_queues(request: Request, state: dict) -> None:
    if state["account"]:
        account_id = state["account"]["id"]
        await request.app.state.indexer.restore(account_id)
        await request.app.state.preview_queue.restore(account_id)


@api.get("/auth/status")
async def auth_status(request: Request):
    state = await request.app.state.telegram.status()
    await restore_queues(request, state)
    return state


@api.post("/auth/send-code")
async def send_code(request: Request, payload: Login):
    return await request.app.state.telegram.send_code(
        payload.phone.get_secret_value(),
        payload.api_id,
        payload.api_hash.get_secret_value() if payload.api_hash else None,
    )


@api.post("/auth/verify-code")
async def verify_code(request: Request, payload: Code):
    state = await request.app.state.telegram.verify_code(payload.code.get_secret_value().strip())
    await restore_queues(request, state)
    return state


@api.post("/auth/verify-password")
async def verify_password(request: Request, payload: Password):
    state = await request.app.state.telegram.verify_password(payload.password.get_secret_value())
    await restore_queues(request, state)
    return state


@api.post("/auth/logout")
async def logout(request: Request):
    await request.app.state.preview_queue.stop()
    await request.app.state.indexer.stop()
    await request.app.state.telegram.logout()
    request.app.state.catalog_cache.clear()
    return {"ok": True}


@api.get("/chats")
async def chats(
    request: Request,
    q: str = Query("", max_length=250),
    kind: Literal["private", "group", "supergroup", "channel", "saved"] | None = None,
    archived: bool | None = None,
    favorite: bool | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=200),
):
    account = authorized(request)
    query = select(Chat).where(Chat.account_id == account.id, Chat.available.is_(True))
    if q:
        query = query.where(func.unicode_fold(Chat.title).contains(q.casefold(), autoescape=True))
    if kind is not None:
        query = query.where(Chat.chat_type == kind)
    if archived is not None:
        query = query.where(Chat.archived == archived)
    if favorite is not None:
        query = query.where(Chat.favorite == favorite)
    async with request.app.state.db.sessions() as session:
        results = (
            await session.scalars(
                query.order_by(
                    Chat.media_count.desc(),
                    Chat.favorite.desc(),
                    func.unicode_fold(Chat.title),
                    Chat.id,
                )
                .offset(offset)
                .limit(limit + 1)
            )
        ).all()
    return {
        "items": [fields(chat, "avatar_path") for chat in results[:limit]],
        "next_offset": offset + limit if len(results) > limit else None,
    }


@api.post("/chats/refresh")
async def refresh_chats(request: Request):
    await request.app.state.chats.refresh()
    return {"ok": True}


@api.get("/chats/{chat_id}")
async def chat_info(request: Request, chat_id: int):
    account = authorized(request)
    async with request.app.state.db.sessions() as session:
        chat = await owned_chat(session, account.id, chat_id)
        job = await session.scalar(
            select(Job)
            .where(
                Job.chat_id == chat.id,
            )
            .order_by(Job.status.in_(OPEN).desc(), Job.id.desc())
            .limit(1)
        )
        return {**fields(chat, "avatar_path"), "job": job_info(job) if job else None}


@api.patch("/chats/{chat_id}")
async def favorite_chat(request: Request, chat_id: int, payload: Favorite):
    account = authorized(request)
    async with request.app.state.db.sessions.begin() as session:
        chat = await owned_chat(session, account.id, chat_id)
        chat.favorite = payload.favorite
    return {"favorite": chat.favorite}


@api.get("/chats/{chat_id}/topics")
async def topics(
    request: Request,
    chat_id: int,
    q: str = Query("", max_length=150),
    offset_topic: int = Query(0, ge=0),
    offset_id: int = Query(0, ge=0),
    offset_date: datetime | None = None,
):
    account = authorized(request)
    async with request.app.state.db.sessions() as session:
        chat = await owned_chat(session, account.id, chat_id)
    return await request.app.state.chats.topics(chat, q, offset_topic, offset_id, offset_date)


@api.get("/chats/{chat_id}/avatar")
async def avatar(request: Request, chat_id: int):
    account = authorized(request)
    async with request.app.state.db.sessions() as session:
        chat = await owned_chat(session, account.id, chat_id)
    return await request.app.state.files.avatar(chat)


@api.get("/chats/{chat_id}/media")
async def list_media(
    request: Request, chat_id: int, filters: Annotated[catalog.PageFilters, Query()]
):
    account = authorized(request)
    db = request.app.state.db
    async with db.sessions() as session:
        chat = await owned_chat(session, account.id, chat_id)
    payload = await request.app.state.catalog_cache.page(account.id, filters, chat)
    return Response(payload, media_type="application/json")


@api.get("/media")
async def library_media(request: Request, filters: Annotated[catalog.LibraryFilters, Query()]):
    account = authorized(request)
    payload = await request.app.state.catalog_cache.page(account.id, filters)
    return Response(payload, media_type="application/json")


async def media_record(request: Request, media_id: int) -> tuple[Media, Chat]:
    account = authorized(request)
    async with request.app.state.db.sessions() as session:
        return await owned_media(session, account.id, media_id)


@api.get("/media/{media_id}/analysis")
async def analysis_status(request: Request, media_id: int):
    return await request.app.state.analyzer.status(*(await media_record(request, media_id)))


@api.post("/media/{media_id}/analysis")
async def analyze_media(request: Request, media_id: int):
    return await request.app.state.analyzer.process(authorized(request).id, media_id)


@api.post("/media/analysis/next")
async def analyze_next(request: Request, after: int = Query(0, ge=0)):
    account_id = authorized(request).id
    analyzer = request.app.state.analyzer
    media_id = await analyzer.next_id(account_id, after)
    if media_id is None:
        return {"next": None}
    try:
        await analyzer.process(account_id, media_id)
    except HTTPException as error:
        if error.status_code not in {403, 404, 409, 422}:
            raise
        return {"next": media_id, "error": error.detail}
    return {"next": media_id, "error": None}


@api.post("/media/{media_id}/preview-analysis")
async def analyze_preview(request: Request, media_id: int):
    indexed = await request.app.state.previews.process(authorized(request).id, media_id)
    if not indexed:
        raise HTTPException(422, "Отдельное превью недоступно или слишком простое для сравнения.")
    return {"indexed": True}


@api.post("/media/preview-analysis/next")
async def analyze_next_preview(request: Request, after: int = Query(0, ge=0)):
    account_id = authorized(request).id
    previews = request.app.state.previews
    media_id = await previews.next_id(account_id, after)
    if media_id is None:
        return {"next": None}
    try:
        indexed = await previews.process(account_id, media_id)
    except HTTPException as error:
        if error.status_code not in {403, 404, 409, 422}:
            raise
        return {"next": media_id, "error": error.detail}
    return {"next": media_id, "skipped": not indexed}


@api.get("/media/preview-analysis/queue")
async def preview_queue_status(request: Request):
    return await request.app.state.preview_queue.status(authorized(request).id)


@api.post("/media/preview-analysis/queue")
async def preview_queue_start(request: Request):
    await request.app.state.preview_queue.start(authorized(request).id)
    return {"ok": True}


@api.post("/media/preview-analysis/queue/pause")
async def preview_queue_pause(request: Request):
    await request.app.state.preview_queue.operate(authorized(request).id, "pause")
    return {"ok": True}


@api.get("/media/{media_id}")
async def media_detail(request: Request, media_id: int):
    return catalog.media_info(*(await media_record(request, media_id)))


@api.get("/media/{media_id}/thumbnail")
async def thumbnail(request: Request, media_id: int):
    return await request.app.state.files.thumbnail(*(await media_record(request, media_id)))


async def deliver(request: Request, media_id: int, download: bool = False):
    item, chat = await media_record(request, media_id)
    return await request.app.state.files.response(
        item,
        chat,
        request.headers.get("range"),
        download,
        request.method == "HEAD",
    )


@api.head("/media/{media_id}/stream", include_in_schema=False)
@api.get("/media/{media_id}/stream")
async def stream(request: Request, media_id: int):
    return await deliver(request, media_id)


@api.head("/media/{media_id}/download", include_in_schema=False)
@api.get("/media/{media_id}/download")
async def download(request: Request, media_id: int):
    return await deliver(request, media_id, True)


@api.post("/media/{media_id}/save")
async def save(request: Request, media_id: int):
    await request.app.state.files.update_copy(authorized(request).id, media_id, remove=False)
    return {"ok": True}


@api.delete("/media/{media_id}/save")
async def remove_copy(request: Request, media_id: int):
    await request.app.state.files.update_copy(authorized(request).id, media_id, remove=True)
    return {"ok": True}


@api.get("/media/{media_id}/message-link")
async def original(request: Request, media_id: int):
    item, chat = await media_record(request, media_id)
    return {"url": message_link(chat, item.message_id, item.topic_id)}


@api.post("/chats/{chat_id}/index")
async def index_chat(request: Request, chat_id: int, payload: IndexRequest):
    return await request.app.state.indexer.start(authorized(request).id, chat_id, payload)


@api.get("/indexing/queue")
async def indexing_queue(request: Request):
    return await request.app.state.indexer.queue_status(authorized(request).id)


@api.post("/indexing/queue")
async def enqueue_all_chats(request: Request, payload: QueueRequest | None = None):
    account_id = authorized(request).id
    await request.app.state.chats.refresh()
    state = request.app.state
    async with state.queue_actions:
        result = await state.indexer.start_all(account_id)
        if payload and payload.include_previews:
            await state.preview_queue.start(account_id)
            result["previews_queued"] = True
    return result


@api.post("/indexing/queue/{action}")
async def control_indexing_queue(
    request: Request,
    action: Literal["pause", "resume", "cancel"],
):
    account_id = authorized(request).id
    state = request.app.state
    async with state.queue_actions:
        if action == "resume":
            chats = await state.indexer.operate_queue(account_id, action)
            previews = await state.preview_queue.operate(account_id, action)
        else:
            previews = await state.preview_queue.operate(account_id, action)
            chats = await state.indexer.operate_queue(account_id, action)
    return {"chats": chats, "previews": previews}


@api.get("/indexing/{job_id}/status")
async def job_status(request: Request, job_id: int):
    account = authorized(request)
    async with request.app.state.db.sessions() as session:
        job = await request.app.state.indexer.owned_job(session, account.id, job_id)
        return job_info(job)


@api.post("/indexing/{job_id}/{action}")
async def job_action(
    request: Request,
    job_id: int,
    action: Literal["pause", "resume", "cancel"],
):
    return await request.app.state.indexer.operate(authorized(request).id, job_id, action)


@api.get("/indexing/{job_id}/events")
async def job_events(request: Request, job_id: int):
    async with request.app.state.db.sessions() as session:
        await request.app.state.indexer.owned_job(session, authorized(request).id, job_id)

    async def updates():
        while not await request.is_disconnected():
            try:
                state = await job_status(request, job_id)
            except HTTPException:
                yield "event: closed\ndata: {}\n\n"
                return
            yield f"data: {json.dumps(state, ensure_ascii=False)}\n\n"
            if state["status"] not in OPEN:
                return
            await asyncio.sleep(1.5)

    return StreamingResponse(
        updates(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@api.get("/chats/{chat_id}/stats")
async def chat_stats(request: Request, chat_id: int, filters: Annotated[catalog.Filters, Query()]):
    db = request.app.state.db
    account = authorized(request)
    async with db.sessions() as session:
        chat = await owned_chat(session, account.id, chat_id)
    return await catalog.statistics(db, account.id, chat, filters)


@api.get("/stats")
async def stats(request: Request):
    return await catalog.statistics(
        request.app.state.db, authorized(request).id, None, catalog.Filters()
    )


@api.get("/chats/{chat_id}/export")
async def export(
    request: Request, chat_id: int, filters: Annotated[catalog.ExportFilters, Query()]
):
    account = authorized(request)
    db = request.app.state.db
    async with db.sessions() as session:
        chat = await owned_chat(session, account.id, chat_id)
    return await catalog.export(db, chat, filters, request.app.state.config.data_dir)


@api.get("/settings")
async def settings(request: Request):
    cache = request.app.state.cache
    account = request.app.state.telegram.account
    downloads = await request.app.state.files.downloads_bytes(account.id if account else None)
    return {"cache_mb": cache.budget // 1048576, "cache_bytes": cache.size, "downloads_bytes": downloads}


@api.patch("/settings")
async def update_settings(request: Request, payload: SettingsPatch):
    query = insert(Setting).values(key="cache", value={"cache_mb": payload.cache_mb})
    async with request.app.state.db.sessions.begin() as session:
        await session.execute(
            query.on_conflict_do_update(
                index_elements=[Setting.key], set_={"value": query.excluded.value}
            )
        )
    await request.app.state.cache.configure(payload.cache_mb * 1048576)
    return await settings(request)


@api.post("/cache/clear")
async def clear_cache(request: Request):
    await request.app.state.cache.clear()
    request.app.state.catalog_cache.clear()
    return await settings(request)


@api.get("/presets")
async def presets(request: Request):
    account = authorized(request)
    async with request.app.state.db.sessions() as session:
        results = (
            await session.scalars(
                select(Preset).where(Preset.account_id == account.id).order_by(Preset.name)
            )
        ).all()
    return [fields(item, "account_id") for item in results]


@api.post("/presets")
async def save_preset(request: Request, payload: PresetRequest):
    account = authorized(request)
    name = payload.name.strip()
    if not name:
        raise HTTPException(422, "Введите имя набора.")
    query = insert(Preset).values(
        account_id=account.id, name=name, filters_json=payload.filters.model_dump(mode="json")
    )
    async with request.app.state.db.sessions.begin() as session:
        preset = await session.scalar(
            query.on_conflict_do_update(
                index_elements=[Preset.account_id, Preset.name],
                set_={"filters_json": query.excluded.filters_json},
            ).returning(Preset)
        )
    return fields(preset, "account_id")


@api.delete("/presets/{preset_id}")
async def delete_preset(request: Request, preset_id: int):
    account = authorized(request)
    async with request.app.state.db.sessions.begin() as session:
        preset = await session.scalar(
            select(Preset).where(Preset.account_id == account.id, Preset.id == preset_id)
        )
        if not preset:
            raise HTTPException(404, "Набор не найден.")
        await session.delete(preset)
    return {"ok": True}
