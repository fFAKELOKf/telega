import asyncio
import csv
import io
import json
import re
import tempfile
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from openpyxl import Workbook
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import case, func, literal_column, or_, select, table
from starlette.background import BackgroundTask

from .chats import message_link
from .db import Chat, Database, LocalAnalysis, Media, PreviewAnalysis, fields
from .metadata import iso_date
from .visual import HASH_BITS, SIMILAR_LIMIT

MediaType = Literal[
    "video",
    "photo",
    "animation",
    "round_video",
    "audio",
    "voice",
    "document",
    "archive",
    "pdf",
    "sticker",
    "other",
]
Sort = Literal[
    "date",
    "indexed",
    "duration",
    "size",
    "name",
    "width",
    "height",
    "pixels",
    "type",
    "sender",
]
VIDEO = ("video", "round_video")


class Filters(BaseModel):
    recognized_only: bool = False
    q: str = Field("", max_length=250)
    media_type: MediaType | None = None
    extension: str | None = Field(None, max_length=40)
    mime_type: str | None = Field(None, max_length=150)
    name: str | None = Field(None, max_length=250)
    text: str | None = Field(None, max_length=250)
    caption: str | None = Field(None, max_length=250)
    sender: str | None = Field(None, max_length=250)
    sender_id: int | None = None
    min_duration: float | None = Field(None, ge=0, allow_inf_nan=False)
    max_duration: float | None = Field(None, ge=0, allow_inf_nan=False)
    min_size: int | None = Field(None, ge=0, le=2**63 - 1)
    max_size: int | None = Field(None, ge=0, le=2**63 - 1)
    width: int | None = Field(None, ge=1, le=100_000)
    height: int | None = Field(None, ge=1, le=100_000)
    resolution: int | None = Field(None, ge=1, le=100_000)
    orientation: Literal["portrait", "landscape", "square"] | None = None
    aspect: str | None = Field(None, pattern=r"^[1-9]\d{0,3}:[1-9]\d{0,3}$")
    from_date: datetime | None = None
    to_date: datetime | None = None
    has_caption: bool | None = None
    local: bool | None = None
    topic_id: int | None = Field(None, ge=1)
    sort: Sort = "date"
    order: Literal["asc", "desc"] = "desc"

    @model_validator(mode="after")
    def valid_ranges(self):
        for low, high in (
            (self.min_duration, self.max_duration),
            (self.min_size, self.max_size),
            (
                iso_date(self.from_date) if self.from_date else None,
                iso_date(self.to_date) if self.to_date else None,
            ),
        ):
            if low is not None and high is not None and low > high:
                raise ValueError("Нижняя граница больше верхней.")
        return self


class PageFilters(Filters):
    offset: int = Field(0, ge=0, le=10_000_000)
    limit: int = Field(60, ge=1, le=150)


class LibraryFilters(PageFilters):
    duplicates: bool = False
    duplicate_of: int | None = Field(None, ge=1)
    similar_to: int | None = Field(None, ge=1)


class ExportFilters(Filters):
    format: Literal["csv", "xlsx", "json"] = "csv"


def fold(column):
    return func.unicode_fold(column)


def predicate(account_id: int, chat_id: int | None, filters: Filters, fts: bool):
    parts = [Media.account_id == account_id, Media.is_deleted.is_(False)]
    if chat_id is not None:
        parts.append(Media.chat_id == chat_id)
    else:
        parts.append(
            Media.chat_id.in_(
                select(Chat.id).where(Chat.account_id == account_id, Chat.available.is_(True))
            )
        )
    for column, value in (
        (Media.media_type, filters.media_type),
        (Media.extension, filters.extension),
        (Media.mime_type, filters.mime_type),
        (Media.sender_id, filters.sender_id),
        (Media.width, filters.width),
        (Media.height, filters.height),
        (Media.topic_id, filters.topic_id),
    ):
        if value is not None:
            parts.append(
                column
                == (
                    value.lower().lstrip(".")
                    if column is Media.extension
                    else value.lower()
                    if column is Media.mime_type
                    else value
                )
            )
    for column, value in (
        (Media.file_name, filters.name),
        (Media.message_text, filters.text),
        (Media.caption, filters.caption),
        (Media.sender_name, filters.sender),
    ):
        if value:
            parts.append(fold(column).contains(value.casefold(), autoescape=True))
    for column, low, high in (
        (Media.duration, filters.min_duration, filters.max_duration),
        (Media.file_size, filters.min_size, filters.max_size),
        (
            Media.message_date,
            iso_date(filters.from_date) if filters.from_date else None,
            iso_date(filters.to_date) if filters.to_date else None,
        ),
    ):
        if low is not None:
            parts.append(column >= low)
        if high is not None:
            parts.append(column <= high)
    if filters.resolution is not None:
        parts.append(func.min(Media.width, Media.height) == filters.resolution)
    if filters.orientation:
        parts.append(
            {
                "portrait": Media.height > Media.width,
                "landscape": Media.width > Media.height,
                "square": Media.width == Media.height,
            }[filters.orientation]
        )
    if filters.aspect:
        width, height = map(int, filters.aspect.split(":"))
        parts.append(
            func.abs(Media.width * height - Media.height * width) <= Media.height * width * 0.02
        )
    if filters.has_caption is not None:
        parts.append(
            (func.coalesce(Media.caption, "") != "")
            if filters.has_caption
            else (func.coalesce(Media.caption, "") == "")
        )
    if filters.local is not None:
        parts.append(
            Media.local_file_path.is_not(None) if filters.local else Media.local_file_path.is_(None)
        )
    q = filters.q.strip()
    recognized = select(LocalAnalysis.media_id).where(
        LocalAnalysis.media_id == Media.id,
        LocalAnalysis.file_key == Media.local_file_path,
        LocalAnalysis.recognized_text != "",
        Media.protected.is_(False),
        Media.chat_id.in_(select(Chat.id).where(Chat.protected.is_(False))),
    )
    if q:
        recognized = recognized.where(
            fold(LocalAnalysis.recognized_text).contains(q.casefold(), autoescape=True)
        )
    if filters.recognized_only:
        parts.append(recognized.exists())
    elif q:
        tokens = re.findall(r"[^\W_]+", q, re.UNICODE)
        if fts and tokens:
            match = " ".join(f'"{token}"*' for token in tokens)
            indexed = Media.id.in_(
                select(literal_column("rowid"))
                .select_from(literal_fts)
                .where(literal_column("media_fts").match(match))
            )
        else:
            indexed = or_(
                *(
                    fold(col).contains(q.casefold(), autoescape=True)
                    for col in (
                        Media.file_name,
                        Media.caption,
                        Media.message_text,
                        Media.sender_name,
                    )
                )
            )
        parts.append(or_(indexed, recognized.exists()))
    return parts


literal_fts = table("media_fts")


def order_by(filters: Filters) -> tuple:
    column = {
        "date": Media.message_date,
        "indexed": Media.indexed_at,
        "duration": Media.duration,
        "size": Media.file_size,
        "name": fold(Media.file_name),
        "width": Media.width,
        "height": Media.height,
        "pixels": Media.width * Media.height,
        "type": Media.media_type,
        "sender": fold(Media.sender_name),
    }[filters.sort]
    if filters.order == "asc":
        return column.asc().nulls_last(), Media.id.asc()
    return column.desc().nulls_last(), Media.id.desc()


def media_info(item: Media, chat: Chat) -> dict:
    return {
        **fields(item, "local_file_path", "thumbnail_path", "last_seen_job_id", "is_deleted"),
        "chat_title": chat.title,
        "telegram_chat_id": chat.telegram_chat_id,
        "local": item.local_file_path is not None,
        "protected": item.protected or chat.protected,
        "message_link": message_link(chat, item.message_id, item.topic_id),
    }


def attachment_kind():
    # Only native photos receive a JPG extension without a filename from metadata().
    # Document filenames and extensions are populated together.
    return case(
        (
            (Media.media_type == "photo") & Media.file_name.is_(None) & (Media.extension == "jpg"),
            "photo",
        ),
        else_="document",
    )


async def page_media(
    db: Database,
    account_id: int,
    filters: PageFilters,
    chat: Chat | None = None,
) -> dict:
    criteria = predicate(account_id, chat.id if chat else None, filters, db.fts)
    query = select(Media, Chat).join(Chat, Chat.id == Media.chat_id)
    async with db.sessions() as session:
        similarity = isinstance(filters, LibraryFilters) and filters.similar_to is not None
        ordering = order_by(filters)
        if similarity:
            visible = (
                select(PreviewAnalysis.media_id, PreviewAnalysis.kind, PreviewAnalysis.fingerprint)
                .join(Media, PreviewAnalysis.media_id == Media.id)
                .join(Chat, Media.chat_id == Chat.id)
                .where(
                    Media.account_id == account_id,
                    Chat.account_id == account_id,
                    Chat.available.is_(True),
                    Media.is_deleted.is_(False),
                    Media.protected.is_(False),
                    Chat.protected.is_(False),
                    PreviewAnalysis.file_id == Media.telegram_document_id,
                    Media.thumbnail_available.is_(True),
                    PreviewAnalysis.fingerprint.is_not(None),
                )
            )
            seed = (
                await session.execute(visible.where(Media.id == filters.similar_to))
            ).one_or_none()
            if seed is None:
                raise HTTPException(404, "Сначала проиндексируйте превью этого файла.")
            distance = func.visual_distance(PreviewAnalysis.fingerprint, seed.fingerprint)
            ranked = (
                visible.with_only_columns(
                    Media.id.label("media_id"),
                    distance.label("distance"),
                    maintain_column_froms=True,
                )
                .where(PreviewAnalysis.kind == seed.kind, Media.id != seed.media_id)
                .cte("similar")
                .prefix_with("MATERIALIZED")
            )
            query = query.join(ranked, Media.id == ranked.c.media_id).add_columns(ranked.c.distance)
            criteria.append(ranked.c.distance <= SIMILAR_LIMIT)
            ordering = (ranked.c.distance, *ordering)
        library_groups = not similarity and isinstance(filters, LibraryFilters)
        if library_groups:
            visible = predicate(account_id, None, Filters(), db.fts)
            kind = attachment_kind()
            file_id = Media.telegram_document_id
            groups = select(
                file_id.label("file_id"),
                kind.label("kind"),
                func.count().label("copies"),
            ).where(*visible, file_id.is_not(None))
            if filters.duplicate_of is not None:
                seed = (
                    await session.execute(
                        select(file_id, kind).where(
                            *visible, Media.id == filters.duplicate_of, file_id.is_not(None)
                        )
                    )
                ).one_or_none()
                if seed is None:
                    raise HTTPException(404, "Файл для сравнения не найден.")
                groups = groups.where(file_id == seed[0], kind == seed[1])
            duplicates = groups.group_by(file_id, kind).having(func.count() > 1).subquery()
            if filters.duplicate_of is None:
                # Rank only matching occurrences. Missing Telegram IDs remain individual files.
                ranked = (
                    select(
                        Media.id.label("media_id"),
                        func.row_number()
                        .over(
                            partition_by=(file_id, kind, case((file_id.is_(None), Media.id))),
                            order_by=ordering,
                        )
                        .label("position"),
                    )
                    .where(*criteria)
                    .subquery()
                )
                query = query.join(
                    ranked, (Media.id == ranked.c.media_id) & (ranked.c.position == 1)
                )
                criteria = []
            query = query.join(
                duplicates,
                (file_id == duplicates.c.file_id) & (kind == duplicates.c.kind),
                isouter=not (filters.duplicates or filters.duplicate_of is not None),
            )
            query = query.add_columns(duplicates.c.copies)
        query = query.where(*criteria)
        total = await session.scalar(
            select(func.count()).select_from(
                query.with_only_columns(Media.id, maintain_column_froms=True).subquery()
            )
        )
        results = (
            await session.execute(
                query.order_by(*ordering).offset(filters.offset).limit(filters.limit + 1)
            )
        ).all()
    items = []
    for row in results[: filters.limit]:
        values = media_info(row[0], row[1])
        if similarity:
            values["similarity"] = round(100 * (1 - row[2] / HASH_BITS))
        if library_groups and row[2] is not None:
            values["duplicate_count"] = row[2]
        items.append(values)
    return {
        "items": items,
        "total": total,
        "next_offset": filters.offset + filters.limit if len(results) > filters.limit else None,
    }


async def statistics(db: Database, account_id: int, chat: Chat | None, filters: Filters) -> dict:
    criteria = predicate(account_id, chat.id if chat else None, filters, db.fts)

    async with db.sessions() as session:

        async def breakdown(label, limit: int | None = None, extra=()):
            count = func.count().label("total")
            query = select(label.label("label"), count).where(*criteria, *extra).group_by(label)
            if limit:
                query = query.order_by(count.desc()).limit(limit)
            else:
                query = query.order_by(label)
            return [dict(record) for record in (await session.execute(query)).mappings()]

        size = Media.file_size
        duration = case((Media.media_type.in_(VIDEO), Media.duration))
        metrics = (
            (
                await session.execute(
                    select(
                        func.count().label("total"),
                        func.sum(size).label("bytes"),
                        func.avg(size).label("avg_bytes"),
                        func.sum(duration).label("seconds"),
                        func.avg(duration).label("avg_seconds"),
                    ).where(*criteria)
                )
            )
            .mappings()
            .one()
        )
        extremes = {}
        for key, field, extra in (
            ("largest", size, size.is_not(None)),
            ("longest", Media.duration, Media.media_type.in_(VIDEO) & Media.duration.is_not(None)),
        ):
            row = (
                (
                    await session.execute(
                        select(Media.id, Media.file_name, field.label("value"))
                        .where(
                            *criteria,
                            extra,
                        )
                        .order_by(field.desc(), Media.id.desc())
                        .limit(1)
                    )
                )
                .mappings()
                .first()
            )
            extremes[key] = dict(row) if row else None
        mib = 1024 * 1024
        sizes = case(
            (size.is_(None), "Неизвестно"),
            (size < mib, "< 1 МБ"),
            (size < 10 * mib, "1–10 МБ"),
            (size < 50 * mib, "10–50 МБ"),
            (size < 100 * mib, "50–100 МБ"),
            (size < 500 * mib, "100–500 МБ"),
            (size < 1024 * mib, "500 МБ – 1 ГБ"),
            (size < 2048 * mib, "1–2 ГБ"),
            else_="≥ 2 ГБ",
        )
        lengths = case(
            (duration.is_(None), "Неизвестно"),
            (duration < 30, "< 30 сек"),
            (duration < 60, "30–60 сек"),
            (duration < 300, "1–5 мин"),
            (duration < 600, "5–10 мин"),
            (duration < 1800, "10–30 мин"),
            (duration < 3600, "30–60 мин"),
            else_="≥ 1 ч",
        )
        complete = (
            chat.history_complete
            if chat
            else not bool(
                await session.scalar(
                    select(Chat.id)
                    .where(
                        Chat.account_id == account_id,
                        Chat.available.is_(True),
                        Chat.history_complete.is_(False),
                    )
                    .limit(1)
                )
            )
        )
        return {
            **dict(metrics),
            **extremes,
            "complete": complete,
            "by_type": await breakdown(Media.media_type),
            "by_size": await breakdown(sizes),
            "by_duration": await breakdown(lengths, extra=(Media.media_type.in_(VIDEO),)),
            "by_month": await breakdown(func.substr(Media.message_date, 1, 7)),
            "by_sender": await breakdown(func.coalesce(Media.sender_name, "Неизвестно"), 20),
        }


def duration_label(value: float | None) -> str | None:
    if value is None:
        return None
    minutes, seconds = divmod(int(value), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


EXPORT_COLUMNS = (
    "chat",
    "message_id",
    "sender",
    "file_name",
    "type",
    "bytes",
    "mb",
    "seconds",
    "duration",
    "resolution",
    "date",
    "caption",
    "message_link",
)


def spreadsheet_value(value):
    if isinstance(value, str):
        value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\r", "\n", "\t")):
            return "'" + value
    return value


async def export_rows(db: Database, chat: Chat, filters: ExportFilters) -> AsyncIterator[dict]:
    query = (
        select(Media)
        .where(*predicate(chat.account_id, chat.id, filters, db.fts))
        .order_by(*order_by(filters))
        .execution_options(yield_per=200)
    )
    async with db.sessions() as session:
        result = await session.stream_scalars(query)
        try:
            async for item in result:
                yield dict(
                    zip(
                        EXPORT_COLUMNS,
                        (
                            chat.title,
                            item.message_id,
                            item.sender_name,
                            item.file_name,
                            item.media_type,
                            item.file_size,
                            round(item.file_size / 1048576, 3)
                            if item.file_size is not None
                            else None,
                            item.duration,
                            duration_label(item.duration),
                            f"{item.width}×{item.height}" if item.width and item.height else None,
                            item.message_date,
                            None if item.protected or chat.protected else item.caption,
                            message_link(chat, item.message_id, item.topic_id),
                        ),
                        strict=True,
                    )
                )
        finally:
            await result.close()


async def export(db: Database, chat: Chat, filters: ExportFilters, temp_dir: Path):
    if filters.format == "xlsx":
        with tempfile.NamedTemporaryFile(dir=temp_dir, suffix=".xlsx", delete=False) as temp:
            path = Path(temp.name)
        workbook = Workbook(write_only=True)
        try:
            sheet = workbook.create_sheet("Media")
            sheet.append(EXPORT_COLUMNS)
            row_count = 1
            async for row in export_rows(db, chat, filters):
                if row_count >= 1_048_576:
                    sheet = workbook.create_sheet()
                    sheet.append(EXPORT_COLUMNS)
                    row_count = 1
                sheet.append([spreadsheet_value(value) for value in row.values()])
                row_count += 1
            await asyncio.to_thread(workbook.save, path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        finally:
            workbook.close()
        return FileResponse(
            path,
            filename="media.xlsx",
            background=BackgroundTask(path.unlink, missing_ok=True),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    async def output():
        if filters.format == "json":
            yield "["
            first = True
            async for row in export_rows(db, chat, filters):
                yield ("" if first else ",") + json.dumps(row, ensure_ascii=False)
                first = False
            yield "]"
        else:
            yield "\ufeff"
            buffer = io.StringIO(newline="")
            writer = csv.writer(buffer)
            writer.writerow(EXPORT_COLUMNS)
            yield buffer.getvalue()
            async for row in export_rows(db, chat, filters):
                buffer.seek(0)
                buffer.truncate()
                writer.writerow([spreadsheet_value(value) for value in row.values()])
                yield buffer.getvalue()

    return StreamingResponse(
        output(),
        media_type="application/json" if filters.format == "json" else "text/csv",
        headers={"Content-Disposition": f'attachment; filename="media.{filters.format}"'},
    )
