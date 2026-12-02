import asyncio
import json
import shutil
import tempfile
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from .db import Chat, Database, LocalAnalysis, Media, PreviewAnalysis
from .files import MediaFiles, owned_media
from .visual import FRAME_SIDE, frame_hashes

PDF_PAGES = 20
TEXT_LIMIT = 60_000
PREVIEW_TYPES = ("photo", "video", "round_video", "animation")
FFMPEG_FORMATS = "image2,png_pipe,jpeg_pipe,webp_pipe,bmp_pipe,tiff_pipe,gif,avif"


def analysis_kind(item: Media) -> str | None:
    if item.media_type == "pdf":
        return "pdf"
    if item.media_type == "photo" or item.mime_type == "image/gif":
        return "photo"
    return None


def analysis_response(record: LocalAnalysis | None) -> dict:
    return {
        "processed": record is not None,
        "recognized_text": record.recognized_text if record else None,
    }


async def run_tool(name: str, *args: str, limit: int = 300_000) -> bytes:
    exe = shutil.which(name)
    if exe is None:
        raise HTTPException(503, f"Установите {name} и добавьте его в PATH.")
    process = await asyncio.create_subprocess_exec(
        exe,
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(18):
            output = bytearray()
            while data := await process.stdout.read(65536):
                output.extend(data)
                if len(output) > limit:
                    raise HTTPException(422, "Файл превысил допустимый объём обработки.")
            if await process.wait():
                raise HTTPException(422, f"{name} не смог обработать этот файл.")
            return bytes(output)
    except TimeoutError as error:
        raise HTTPException(422, f"{name} превысил время обработки.") from error
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            # Drain the pipe so asyncio can finish the subprocess transport.
            await process.communicate()


def ffmpeg_input(path: Path) -> tuple[str, ...]:
    return (
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-threads",
        "1",
        "-max_pixels",
        "40000000",
        "-filter_threads",
        "1",
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        FFMPEG_FORMATS,
        "-i",
        str(path),
    )


async def sample(path: Path) -> list[str]:
    frame = await run_tool(
        "ffmpeg",
        *ffmpeg_input(path),
        "-map",
        "0:v:0",
        "-frames:v",
        "1",
        "-vf",
        f"scale={FRAME_SIDE}:{FRAME_SIDE}:flags=area",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "pipe:1",
        limit=4096,
    )
    return frame_hashes(frame)


async def ocr_language() -> str:
    output = await run_tool("tesseract", "--list-langs", limit=8192)
    known = set(output.decode(errors="replace").splitlines())
    languages = [language for language in ("rus", "eng") if language in known]
    if not languages:
        raise HTTPException(
            503, "Установите языковые данные Tesseract для русского или английского."
        )
    return "+".join(languages)


async def recognize_image(path: Path, languages: str) -> str:
    output = await run_tool("tesseract", str(path), "stdout", "-l", languages)
    return output.decode("utf-8", errors="replace").strip()


async def recognize_pdf(path: Path, temp: Path) -> str:
    data = await run_tool(
        "pdftotext",
        "-f",
        "1",
        "-l",
        str(PDF_PAGES),
        "-enc",
        "UTF-8",
        str(path),
        "-",
        limit=2_000_000,
    )
    pages = data.decode("utf-8", errors="replace").split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    recognized = []
    languages = None
    total = 0
    for page, text in enumerate(pages[:PDF_PAGES], start=1):
        text = text.strip()
        if not text:
            if languages is None:
                languages = await ocr_language()
            prefix = temp / f"page-{page}"
            await run_tool(
                "pdftoppm",
                "-f",
                str(page),
                "-l",
                str(page),
                "-scale-to",
                "1900",
                "-png",
                "-singlefile",
                str(path),
                str(prefix),
            )
            raster = prefix.with_suffix(".png")
            text = await recognize_image(raster, languages)
            raster.unlink(missing_ok=True)
        if text:
            recognized.append(f"[{page}]\n{text}")
            total += len(text)
        if total >= TEXT_LIMIT:
            break
    return "\n\n".join(recognized)[:TEXT_LIMIT]


class Analyzer:
    def __init__(self, db: Database, files: MediaFiles):
        self.db = db
        self.files = files
        self.gate = asyncio.Semaphore(1)

    async def status(self, item: Media, chat: Chat) -> dict:
        if item.protected or chat.protected or not item.local_file_path:
            return analysis_response(None)
        async with self.db.sessions() as session:
            record = await session.get(LocalAnalysis, item.id)
        return analysis_response(
            record if record and record.file_key == item.local_file_path else None
        )

    async def process(self, account_id: int, media_id: int) -> dict:
        async with self.gate:
            async with self.db.sessions() as session:
                item, chat = await owned_media(session, account_id, media_id)
            if item.protected or chat.protected:
                raise HTTPException(403, "В Telegram включена защита контента.")
            kind = analysis_kind(item)
            if not kind:
                raise HTTPException(422, "Распознавание доступно для изображений и PDF.")
            key = self.files.cache_key(item)
            path = self.files.cache.root / "downloads" / key
            if item.local_file_path != key or not path.is_file() or path.is_symlink():
                raise HTTPException(409, "Сначала сохраните вложение в медиатеке.")
            if path.stat().st_size > 128 * 1024 * 1024:
                raise HTTPException(422, "Обработка изображений и PDF ограничена 128 МБ.")
            try:
                async with asyncio.timeout(150):
                    text = await self.inspect(path.resolve(), kind)
            except TimeoutError as error:
                raise HTTPException(422, "Обработка файла заняла слишком много времени.") from error
            self.files.check_account(account_id)
            values = dict(
                media_id=item.id,
                file_key=key,
                kind=kind,
                recognized_text=text,
            )
            query = insert(LocalAnalysis).values(**values)
            async with self.db.sessions.begin() as session:
                current, chat = await owned_media(session, account_id, media_id)
                if current.protected or chat.protected or current.local_file_path != key:
                    raise HTTPException(409, "Вложение изменилось во время обработки.")
                record = await session.scalar(
                    query.on_conflict_do_update(
                        index_elements=[LocalAnalysis.media_id],
                        set_=values,
                    ).returning(LocalAnalysis)
                )
            return analysis_response(record)

    async def inspect(self, path: Path, kind: str) -> str:
        with tempfile.TemporaryDirectory(prefix="tmb-analysis-", dir=self.files.cache.root) as work:
            temp = Path(work)
            if kind == "pdf":
                with path.open("rb") as source:
                    if b"%PDF-" not in source.read(1024):
                        raise HTTPException(422, "Локальный файл не является PDF.")
                return await recognize_pdf(path, temp)
            png = temp / "image.png"
            await run_tool(
                "ffmpeg",
                *ffmpeg_input(path),
                "-map",
                "0:v:0",
                "-frames:v",
                "1",
                "-vf",
                "scale=1900:1900:force_original_aspect_ratio=decrease",
                "-c:v",
                "png",
                "-update",
                "1",
                str(png),
            )
            text = await recognize_image(png, await ocr_language())
            return text[:TEXT_LIMIT]

    async def next_id(self, account_id: int, after: int) -> int | None:
        async with self.db.sessions() as session:
            return await session.scalar(
                select(Media.id)
                .join(Chat)
                .outerjoin(LocalAnalysis, LocalAnalysis.media_id == Media.id)
                .where(
                    Media.account_id == account_id,
                    Chat.account_id == account_id,
                    Media.id > after,
                    Media.local_file_path.is_not(None),
                    Media.is_deleted.is_(False),
                    Chat.available.is_(True),
                    Media.protected.is_(False),
                    Chat.protected.is_(False),
                    (Media.media_type.in_(("photo", "pdf")) | (Media.mime_type == "image/gif")),
                    (
                        LocalAnalysis.media_id.is_(None)
                        | (LocalAnalysis.file_key != Media.local_file_path)
                    ),
                )
                .order_by(Media.id)
                .limit(1)
            )


class PreviewIndexer:
    def __init__(self, db: Database, files: MediaFiles):
        self.db = db
        self.files = files
        self.gate = asyncio.Semaphore(1)

    async def process(self, account_id: int, media_id: int) -> bool:
        async with self.gate:
            async with self.db.sessions() as session:
                item, chat = await owned_media(session, account_id, media_id)
                record = await session.get(PreviewAnalysis, media_id)
            if item.protected or chat.protected:
                raise HTTPException(403, "В Telegram включена защита контента.")
            if (
                item.media_type not in PREVIEW_TYPES
                or not item.thumbnail_available
                or item.telegram_document_id is None
            ):
                raise HTTPException(404, "У файла нет отдельного превью.")
            if record and record.file_id == item.telegram_document_id:
                return bool(record.fingerprint)
            try:
                data = await self.files.thumbnail_bytes(item, chat, prefer_cache=True)
            except HTTPException as error:
                if error.status_code != 404:
                    raise
                data = None
            hashes = []
            if data:
                with tempfile.TemporaryDirectory(
                    prefix="tmb-preview-", dir=self.files.cache.root
                ) as folder:
                    path = Path(folder).resolve() / "preview"
                    path.write_bytes(data)
                    hashes = await sample(path)
            self.files.check_account(account_id)
            values = dict(
                media_id=item.id,
                file_id=item.telegram_document_id,
                kind="photo"
                if item.media_type == "photo" or item.mime_type == "image/gif"
                else "video",
                fingerprint=json.dumps(hashes) if hashes else None,
            )
            query = insert(PreviewAnalysis).values(**values)
            async with self.db.sessions.begin() as session:
                current, chat = await owned_media(session, account_id, media_id)
                if (
                    current.protected
                    or chat.protected
                    or current.telegram_document_id != item.telegram_document_id
                ):
                    raise HTTPException(409, "Вложение изменилось во время обработки.")
                await session.execute(
                    query.on_conflict_do_update(
                        index_elements=[PreviewAnalysis.media_id],
                        set_=values,
                    )
                )
            return bool(hashes)

    async def next_id(self, account_id: int, after: int) -> int | None:
        async with self.db.sessions() as session:
            return await session.scalar(
                select(Media.id)
                .join(Chat)
                .outerjoin(PreviewAnalysis, PreviewAnalysis.media_id == Media.id)
                .where(
                    Media.account_id == account_id,
                    Chat.account_id == account_id,
                    Media.id > after,
                    Media.is_deleted.is_(False),
                    Chat.available.is_(True),
                    Media.protected.is_(False),
                    Chat.protected.is_(False),
                    Media.media_type.in_(PREVIEW_TYPES),
                    Media.telegram_document_id.is_not(None),
                    Media.thumbnail_available.is_(True),
                    PreviewAnalysis.file_id.is_distinct_from(Media.telegram_document_id),
                )
                .order_by(Media.id)
                .limit(1)
            )
