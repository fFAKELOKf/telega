import asyncio
import re
import stat
import tempfile
from collections import OrderedDict
from collections.abc import AsyncGenerator
from contextlib import ExitStack, aclosing, asynccontextmanager
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4
from weakref import WeakValueDictionary

from anyio import CancelScope
from fastapi import HTTPException
from sqlalchemy import delete, select, update
from starlette.responses import Response, StreamingResponse
from starlette.types import Receive, Scope, Send
from telethon import errors, types

from .db import Chat, Database, LocalAnalysis, Media
from .metadata import metadata
from .telegram import Telegram

BLOCK = 512 * 1024
FILE_REFERENCE_ERRORS = (
    errors.FileReferenceExpiredError,
    errors.FileReferenceEmptyError,
    errors.FileReferenceInvalidError,
    errors.FilerefUpgradeNeededError,
)
SAFE_INLINE = {
    "video/mp4",
    "video/webm",
    "video/ogg",
    "video/quicktime",
    "audio/mpeg",
    "audio/ogg",
    "audio/mp4",
    "audio/wav",
    "audio/webm",
    "audio/flac",
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/avif",
}


MIME_BY_EXTENSION = {
    "mp4": "video/mp4",
    "m4v": "video/mp4",
    "webm": "video/webm",
    "mov": "video/quicktime",
    "mp3": "audio/mpeg",
    "oga": "audio/ogg",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "m4a": "audio/mp4",
    "flac": "audio/flac",
    "wav": "audio/wav",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "avif": "image/avif",
}


def read_range(requested: str | None, size: int) -> tuple[int, int, bool]:
    if requested is None:
        return 0, size - 1, False
    invalid = HTTPException(
        416,
        "Диапазон недоступен.",
        headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
    )
    match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", requested.strip(), flags=re.ASCII | re.I)
    if not match or size <= 0:
        raise invalid
    left, right = match.groups()
    if left:
        start = int(left)
        end = min(int(right), size - 1) if right else size - 1
        if start >= size or end < start:
            raise invalid
    elif right and int(right):
        start, end = max(0, size - int(right)), size - 1
    else:
        raise invalid
    return start, end, True


def content_name(name: str | None, media: Media) -> str:
    leaf = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    clean = re.sub(r'[\x00-\x1f\x7f<>:"|?*\u202a-\u202e\u2066-\u2069]', "_", leaf).strip(" .")
    extension = re.sub(r"[^a-z0-9]", "", (media.extension or "").lower())[:10]
    return clean[:180] or (f"telegram-{media.message_id}" + (f".{extension}" if extension else ""))


def image_type(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def disk_io(operation, *args, **kwargs):
    worker = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        # Finish the operation before releasing its lock or closing its file.
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not worker.cancelled():
            worker.exception()
        raise


@asynccontextmanager
async def disk_open(opener, *args, **kwargs):
    stack = ExitStack()
    try:
        yield await disk_io(lambda: stack.enter_context(opener(*args, **kwargs)))
    finally:
        await disk_io(stack.close)


class DiskCache:
    def __init__(self, root: Path, budget: int):
        self.root = root
        self.budget = budget
        self.lock = asyncio.Lock()
        self.entries: OrderedDict[Path, int] = OrderedDict()
        self.size = 0
        existing = []
        for bucket in ("thumbnails", "chunks"):
            for path in (root / bucket).iterdir():
                if path.is_file() and not path.is_symlink():
                    if path.suffix == ".tmp":
                        path.unlink(missing_ok=True)
                    else:
                        status = path.stat()
                        existing.append((status.st_mtime, path, status.st_size))
        for _, path, size in sorted(existing):
            self.entries[path] = size
            self.size += size
        self._trim()

    def _remove_oldest(self):
        path, size = next(iter(self.entries.items()))
        path.unlink(missing_ok=True)
        self.entries.popitem(last=False)
        self.size -= size

    def _trim(self):
        while self.entries and self.size > self.budget:
            self._remove_oldest()

    async def get(self, bucket: str, key: str) -> bytes | None:
        async with self.lock:
            return await disk_io(self._get, self.root / bucket / key)

    def _get(self, path: Path) -> bytes | None:
        if path not in self.entries:
            return None
        try:
            data = path.read_bytes()
            path.touch()
        except FileNotFoundError:
            self.size -= self.entries.pop(path)
            return None
        self.entries.move_to_end(path)
        return data

    async def put(self, bucket: str, key: str, data: bytes) -> None:
        async with self.lock:
            if len(data) > self.budget:
                return
            await disk_io(self._put, self.root / bucket / key, data)

    def _put(self, path: Path, data: bytes):
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_bytes(data)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        self.size -= self.entries.pop(path, 0)
        self.entries[path] = len(data)
        self.size += len(data)
        self._trim()

    async def configure(self, limit: int) -> None:
        async with self.lock:
            self.budget = limit
            await disk_io(self._trim)

    async def clear(self) -> None:
        async with self.lock:
            await disk_io(self._clear)

    def _clear(self):
        while self.entries:
            self._remove_oldest()


async def owned_media(session, account_id: int, media_id: int) -> tuple[Media, Chat]:
    result = (
        await session.execute(
            select(Media, Chat)
            .join(Chat)
            .where(
                Media.id == media_id,
                Media.account_id == account_id,
                Media.is_deleted.is_(False),
                Chat.account_id == account_id,
                Chat.available.is_(True),
            )
        )
    ).one_or_none()
    if result is None:
        raise HTTPException(404, "Медиафайл не найден.")
    return result.Media, result.Chat


MAX_THUMB_BYTES = 1024 * 1024


def select_thumbnail(message):
    sizes = message.document.thumbs if message.document else message.photo.sizes
    visual = sorted(
        (
            size
            for size in sizes or []
            if isinstance(
                size,
                (
                    types.PhotoSize,
                    types.PhotoSizeProgressive,
                    types.PhotoCachedSize,
                ),
            )
        ),
        key=lambda size: size.w * size.h,
    )
    if message.photo and visual:
        largest = visual[-1].w * visual[-1].h
        # Telegram returns the full photo when the largest size is requested.
        visual = [size for size in visual if size.w * size.h < largest]

    def byte_count(size):
        if isinstance(size, types.PhotoSizeProgressive):
            return max(size.sizes, default=MAX_THUMB_BYTES + 1)
        if isinstance(size, types.PhotoSize):
            return size.size
        return len(size.bytes)

    visual = [size for size in visual if 0 < byte_count(size) <= MAX_THUMB_BYTES]
    smaller = [size for size in visual if max(size.w, size.h) <= 640]
    stripped = [
        size
        for size in sizes or []
        if isinstance(size, types.PhotoStrippedSize) and len(size.bytes) <= MAX_THUMB_BYTES
    ]
    return (smaller or visual[:1] or stripped or [None])[-1]


class MediaStreamResponse(StreamingResponse):
    def __init__(
        self,
        source: AsyncGenerator[bytes, None],
        leading: bytes | None,
        *,
        status_code: int,
        media_type: str,
        headers: dict[str, str],
    ):
        self._source = source
        self._chunks = self._iterate(leading)
        super().__init__(self._chunks, status_code=status_code, media_type=media_type, headers=headers)

    async def _iterate(self, leading: bytes | None) -> AsyncGenerator[bytes, None]:
        try:
            if leading is not None:
                yield leading
            async for chunk in self._source:
                yield chunk
        finally:
            with CancelScope(shield=True):
                await self._source.aclose()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with CancelScope(shield=True):
                await self._chunks.aclose()
                # The source is already primed even if sending the headers failed.
                await self._source.aclose()


class MediaFiles:
    def __init__(self, cache: DiskCache, db: Database, telegram: Telegram):
        self.cache = cache
        self.db = db
        self.telegram = telegram
        self.transfers = asyncio.Semaphore(4)
        self.key_locks = [asyncio.Lock() for _ in range(32)]
        self.copy_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

    async def remove_orphaned_downloads(self) -> None:
        query = select(Media.local_file_path).where(Media.local_file_path.is_not(None))
        async with self.db.sessions() as session:
            linked = {path for path in await session.scalars(query) if path is not None}
        await disk_io(self._remove_orphaned_downloads, linked)

    def _remove_orphaned_downloads(self, linked: set[str]) -> None:
        for path in (self.cache.root / "downloads").iterdir():
            if path.name not in linked and (path.is_symlink() or path.is_file()):
                path.unlink(missing_ok=True)

    def check_account(self, account_id: int):
        account, client = self.telegram.authorized()
        if account.id != account_id:
            raise HTTPException(409, "Аккаунт сменился.")
        return client

    async def live(self, item: Media, chat: Chat):
        if item.protected or chat.protected:
            raise HTTPException(403, "В Telegram включена защита контента.")
        if item.telegram_document_id is None:
            raise HTTPException(404, "У сообщения нет доступного файла.")
        client = self.check_account(item.account_id)
        async with self.transfers:
            message = await client.get_messages(chat.telegram_chat_id, ids=item.message_id)
        if not message:
            raise HTTPException(404, "Исходное сообщение недоступно.")
        values = metadata(message, forum=chat.forum)
        if (
            getattr(message.chat, "noforwards", False)
            or getattr(message, "noforwards", False)
            or (values and values["protected"])
        ):
            raise HTTPException(403, "В Telegram включена защита контента.")
        if not values or values.get("telegram_document_id") != item.telegram_document_id:
            raise HTTPException(409, "Вложение изменилось. Синхронизируйте чат.")
        return client, message

    @staticmethod
    def cache_key(item: Media) -> str:
        return f"{item.account_id}-{item.id}-{item.telegram_document_id}"

    async def avatar(self, chat: Chat) -> Response:
        client = self.check_account(chat.account_id)
        key = f"avatar-{chat.account_id}-{chat.id}.img"
        async with self.key_locks[chat.id % len(self.key_locks)]:
            data = await self.cache.get("thumbnails", key)
            if data is None:
                async with self.transfers:
                    data = await client.download_profile_photo(chat.telegram_chat_id, file=bytes)
                if data and image_type(data):
                    await self.cache.put("thumbnails", key, data)
        return self.image_response(data)

    @staticmethod
    def image_response(data: bytes | None) -> Response:
        mime = image_type(data) if data else None
        if not mime:
            raise HTTPException(404, "Изображение предварительного просмотра недоступно.")
        return Response(data, media_type=mime)

    async def thumbnail(self, item: Media, chat: Chat) -> Response:
        return self.image_response(await self.thumbnail_bytes(item, chat))

    async def thumbnail_bytes(
        self, item: Media, chat: Chat, *, prefer_cache: bool = False
    ) -> bytes:
        if item.protected or chat.protected:
            raise HTTPException(403, "В Telegram включена защита контента.")
        if not item.thumbnail_available:
            raise HTTPException(404, "Миниатюра недоступна.")
        self.check_account(item.account_id)
        key = f"thumb-{self.cache_key(item)}.img"
        async with self.key_locks[item.id % len(self.key_locks)]:
            if prefer_cache and (cached := await self.cache.get("thumbnails", key)):
                return cached
            client, message = await self.live(item, chat)
            if cached := await self.cache.get("thumbnails", key):
                return cached
            for attempt in range(2):
                thumb = select_thumbnail(message)
                if thumb is None:
                    raise HTTPException(404, "Отдельная миниатюра недоступна.")
                try:
                    async with self.transfers:
                        data = await client.download_media(message, file=bytes, thumb=thumb)
                    break
                except FILE_REFERENCE_ERRORS:
                    if attempt:
                        raise
                    client, message = await self.live(item, chat)
            if not data or len(data) > MAX_THUMB_BYTES or not image_type(data):
                raise HTTPException(404, "Изображение предварительного просмотра недоступно.")
            await self.cache.put("thumbnails", key, data)
            return data

    async def block(
        self, client, message, item: Media, chat: Chat, offset: int
    ) -> tuple[bytes, object]:
        key = f"file-{self.cache_key(item)}-{offset}.bin"
        async with self.key_locks[hash(key) % len(self.key_locks)]:
            cached = await self.cache.get("chunks", key)
            if cached is not None:
                return cached, message
            for attempt in range(2):
                try:
                    # Telethon requires an aligned offset and a request size no larger than 512 KiB.
                    async with self.transfers:
                        async with client.iter_download(
                            message.media,
                            offset=offset,
                            request_size=BLOCK,
                            chunk_size=BLOCK,
                            limit=1,
                            file_size=item.file_size,
                        ) as iterator:
                            async for chunk in iterator:
                                data = bytes(chunk)
                                break
                            else:
                                data = None
                    break
                except FILE_REFERENCE_ERRORS:
                    if attempt:
                        raise
                    client, message = await self.live(item, chat)
            if data:
                await self.cache.put("chunks", key, data)
                return data, message
            return b"", message

    async def body(
        self, client, message, item: Media, chat: Chat, start: int, end: int | None
    ) -> AsyncGenerator[bytes, None]:
        offset = start // BLOCK * BLOCK
        pending = None
        try:
            while end is None or offset <= end:
                self.check_account(item.account_id)
                if pending is None:
                    data, message = await self.block(client, message, item, chat, offset)
                else:
                    data, message = await pending
                    pending = None
                self.check_account(item.account_id)
                if not data:
                    if end is None:
                        return
                    raise HTTPException(502, "Telegram вернул неполный файл.")
                next_offset = offset + BLOCK
                if len(data) == BLOCK and end is not None and next_offset <= end:
                    pending = asyncio.create_task(
                        self.block(client, message, item, chat, next_offset)
                    )
                left = max(0, start - offset)
                right = min(len(data), end - offset + 1) if end is not None else len(data)
                if right > left:
                    yield data[left:right]
                if len(data) < BLOCK:
                    if end is not None and offset + len(data) <= end:
                        raise HTTPException(502, "Telegram вернул неполный файл.")
                    return
                offset = next_offset
        finally:
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)

    async def response(
        self, item: Media, chat: Chat, requested: str | None, download: bool, head: bool
    ):
        client, message = await self.live(item, chat)
        declared = item.mime_type
        if declared in {None, "application/octet-stream"}:
            declared = MIME_BY_EXTENSION.get(item.extension)
        mime = declared if declared in SAFE_INLINE else "application/octet-stream"
        disposition = "attachment" if download or mime == "application/octet-stream" else "inline"
        name = quote(content_name(item.file_name, item), safe="")
        headers = {"Content-Disposition": f"{disposition}; filename*=UTF-8''{name}"}
        start, end, status = 0, None, 200
        if item.file_size is not None:
            start, end, partial = read_range(requested, item.file_size)
            status = 206 if partial else 200
            headers["Accept-Ranges"] = "bytes"
            headers["Content-Length"] = str(end - start + 1)
            if partial:
                headers["Content-Range"] = f"bytes {start}-{end}/{item.file_size}"
        elif requested is not None:
            raise HTTPException(416, "Размер файла неизвестен. Используйте скачивание.")
        if head:
            return Response(status_code=status, media_type=mime, headers=headers)

        local = self.cache.root / "downloads" / self.cache_key(item)

        async def local_body():
            async with disk_open(local.open, "rb") as file:
                await disk_io(file.seek, start)
                remaining = (end - start + 1) if end is not None else None
                while remaining is None or remaining > 0:
                    self.check_account(item.account_id)
                    data = await disk_io(
                        file.read, BLOCK if remaining is None else min(BLOCK, remaining)
                    )
                    if not data:
                        return
                    yield data
                    if remaining is not None:
                        remaining -= len(data)

        use_local = item.local_file_path and await disk_io(self.local_matches, local, item.file_size)
        body = local_body() if use_local else self.body(client, message, item, chat, start, end)
        try:
            leading = await anext(body, None)
        except FileNotFoundError:
            if not use_local:
                raise
            body = self.body(client, message, item, chat, start, end)
            leading = await anext(body, None)

        return MediaStreamResponse(body, leading, status_code=status, media_type=mime, headers=headers)

    @staticmethod
    def local_matches(path: Path, size: int | None) -> bool:
        try:
            return path.is_file() and (size is None or path.stat().st_size == size)
        except FileNotFoundError:
            return False

    async def update_copy(self, account_id: int, media_id: int, *, remove: bool) -> None:
        async with self.copy_locks.setdefault(media_id, asyncio.Lock()):
            self.check_account(account_id)
            async with self.db.sessions() as session:
                item, chat = await owned_media(session, account_id, media_id)
            if remove:
                await self._remove_copy(item)
            else:
                await self._save_copy(item, chat)

    async def _save_copy(self, item: Media, chat: Chat) -> None:
        client, message = await self.live(item, chat)
        key = self.cache_key(item)
        target = self.cache.root / "downloads" / key
        if item.local_file_path == key and await disk_io(self.local_matches, target, item.file_size):
            return
        temp_path = None
        replaced = False

        def new_output():
            nonlocal temp_path
            output = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
            temp_path = Path(output.name)
            return output

        def install_copy():
            nonlocal replaced
            temp_path.replace(target)
            replaced = True

        try:
            async with disk_open(new_output) as output:
                end = item.file_size - 1 if item.file_size is not None else None
                async with aclosing(self.body(client, message, item, chat, 0, end)) as chunks:
                    async for chunk in chunks:
                        await disk_io(output.write, chunk)
            self.check_account(item.account_id)
            async with self.db.sessions.begin() as session:
                result = await session.execute(
                    update(Media)
                    .where(
                        Media.id == item.id,
                        Media.account_id == item.account_id,
                        Media.is_deleted.is_(False),
                        Media.telegram_document_id == item.telegram_document_id,
                    )
                    .values(local_file_path=key)
                )
                if result.rowcount != 1:
                    raise HTTPException(409, "Вложение изменилось. Повторите запрос.")
                self.check_account(item.account_id)
                await disk_io(install_copy)
        except BaseException:
            if replaced:
                await disk_io(target.unlink, missing_ok=True)
            raise
        finally:
            if temp_path is not None:
                await disk_io(temp_path.unlink, missing_ok=True)

    async def _remove_copy(self, item: Media) -> None:
        key = item.local_file_path
        if key is None:
            return
        target = self.cache.root / "downloads" / self.cache_key(item)
        discarded = target.with_name(f".{target.name}.{uuid4().hex}.deleted")
        try:
            async with self.db.sessions.begin() as session:
                updated = await session.execute(
                    update(Media)
                    .where(
                        Media.id == item.id,
                        Media.account_id == item.account_id,
                        Media.is_deleted.is_(False),
                        Media.local_file_path == key,
                    )
                    .values(local_file_path=None)
                )
                if updated.rowcount != 1:
                    raise HTTPException(409, "Вложение изменилось. Повторите запрос.")
                await session.execute(
                    delete(LocalAnalysis).where(
                        LocalAnalysis.media_id == item.id, LocalAnalysis.file_key == key
                    )
                )
                self.check_account(item.account_id)
                if target.name == key:
                    try:
                        await disk_io(target.replace, discarded)
                    except FileNotFoundError:
                        pass
        except BaseException:
            try:
                await disk_io(discarded.replace, target)
            except FileNotFoundError:
                pass
            raise
        await disk_io(discarded.unlink, missing_ok=True)

    async def downloads_bytes(self, account_id: int | None) -> int:
        if account_id is None:
            return 0
        size = await disk_io(self._downloads_bytes, account_id)
        self.check_account(account_id)
        return size

    def _downloads_bytes(self, account_id: int) -> int:
        size = 0
        for path in (self.cache.root / "downloads").glob(f"{account_id}-*"):
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                size += info.st_size
        return size
