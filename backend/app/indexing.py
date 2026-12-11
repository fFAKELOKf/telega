import asyncio
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert
from telethon import errors, events

from .chats import owned_chat
from .db import Chat, Database, Job, Media, fields, now
from .metadata import iso_date, metadata
from .telegram import NETWORK, REVOKED, Telegram, explain

WORKING = {"queued", "running", "waiting"}
OPEN = WORKING | {"paused"}
PAGE = 75


class IndexRequest(BaseModel):
    mode: Literal["full", "latest", "period", "incremental"] = "full"
    limit: int = Field(default=1000, ge=1, le=1_000_000)
    since: datetime | None = None
    until: datetime | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        if self.mode == "period":
            if (
                self.since is None
                or self.until is None
                or iso_date(self.since) >= iso_date(self.until)
            ):
                raise ValueError("Выберите начало и конец периода в правильном порядке.")
        return self


def job_info(job: Job) -> dict:
    data = fields(job)
    started = datetime.fromisoformat(job.started_at)
    finished = datetime.fromisoformat(job.finished_at) if job.finished_at else datetime.now(UTC)
    seconds = max(0.0, (finished - started).total_seconds())
    total = job.total_messages
    data.update(
        elapsed_seconds=int(seconds),
        rate=round(job.processed_messages / max(seconds, 1), 1),
        percent=100
        if job.status == "done"
        else min(99, int(100 * job.processed_messages / total))
        if total
        else None,
    )
    return data


async def store_media(
    session, chat: Chat, items: list[dict], job_id: int | None, since: str | None = None
) -> int:
    if not items:
        return 0
    stamp = now()
    optional = (
        "telegram_document_id",
        "file_name",
        "file_size",
        "duration",
        "width",
        "height",
        "mime_type",
        "extension",
        "thumbnail_available",
        "document_attributes",
    )
    defaults = dict.fromkeys(optional)
    defaults.update(thumbnail_available=False, document_attributes=[])
    rows = [
        {
            **defaults,
            **item,
            "account_id": chat.account_id,
            "chat_id": chat.id,
            "last_seen_job_id": job_id,
            "is_deleted": False,
            "updated_at": stamp,
            "indexed_at": stamp,
        }
        for item in items
    ]
    statement = insert(Media.__table__)
    changed_attachment = Media.telegram_document_id.is_distinct_from(
        statement.excluded.telegram_document_id
    )
    changed = {
        key: getattr(statement.excluded, key)
        for key in rows[0]
        if key not in {"account_id", "chat_id", "message_id", "indexed_at", "last_seen_job_id"}
    }
    changed["last_seen_job_id"] = func.coalesce(
        statement.excluded.last_seen_job_id, Media.last_seen_job_id
    )
    for key in ("thumbnail_path", "local_file_path"):
        changed[key] = case((changed_attachment, None), else_=getattr(Media, key))
    statement = statement.on_conflict_do_update(
        index_elements=[Media.chat_id, Media.message_id],
        set_=changed,
        where=Media.updated_at <= since if since else None,
    )
    result = await session.execute(statement, rows)
    return result.rowcount if result.rowcount >= 0 else len(items)


class Indexer:
    def __init__(self, db: Database, telegram: Telegram):
        self.db = db
        self.telegram = telegram
        self.gate = asyncio.Semaphore(1)
        self.control = asyncio.Lock()
        self.tasks: dict[int, asyncio.Task] = {}

    def bind(self, client):
        client.add_event_handler(self.on_message, events.NewMessage())
        client.add_event_handler(self.on_message, events.MessageEdited())
        client.add_event_handler(self.on_delete, events.MessageDeleted())

    async def on_message(self, event) -> None:
        account = self.telegram.account
        if account is None:
            return
        async with self.db.sessions.begin() as session:
            chat = await session.scalar(
                select(Chat).where(
                    Chat.account_id == account.id,
                    Chat.telegram_chat_id == event.chat_id,
                    Chat.available.is_(True),
                )
            )
            if chat is None or not (chat.last_sync_at or chat.indexing_status in OPEN):
                return
            item = metadata(event.message, forum=chat.forum)
            if item:
                await store_media(session, chat, [item], None)
            elif isinstance(event, events.MessageEdited.Event):
                await session.execute(
                    update(Media)
                    .where(
                        Media.chat_id == chat.id,
                        Media.message_id == event.id,
                    )
                    .values(is_deleted=True, updated_at=now())
                )

    async def on_delete(self, event) -> None:
        account = self.telegram.account
        if account is None or not event.deleted_ids:
            return
        async with self.db.sessions.begin() as session:
            chat_query = select(Chat.id).where(Chat.account_id == account.id)
            if event.chat_id is not None:
                chat_query = chat_query.where(Chat.telegram_chat_id == event.chat_id)
            else:
                chat_query = chat_query.where(Chat.chat_type.in_(["private", "group", "saved"]))
            await session.execute(
                update(Media)
                .where(Media.chat_id.in_(chat_query), Media.message_id.in_(event.deleted_ids))
                .values(is_deleted=True, updated_at=now())
            )

    async def restore(self, account_id: int) -> None:
        async with self.control:
            async with self.db.sessions() as session:
                result = await session.scalars(
                    select(Job.id)
                    .join(Chat)
                    .where(
                        Chat.account_id == account_id,
                        Chat.available.is_(True),
                        Job.status.in_(WORKING),
                    )
                    .order_by((Job.status == "queued"), Job.id)
                )
                for job_id in result:
                    self.spawn(job_id)

    def spawn(self, job_id: int) -> None:
        task = self.tasks.get(job_id)
        if task is None or task.done():
            self.tasks[job_id] = asyncio.create_task(self.run(job_id))

    @staticmethod
    def new_job(chat: Chat, request: IndexRequest) -> Job:
        chat.indexing_status = "queued"
        return Job(
            chat_id=chat.id,
            mode=request.mode,
            options=request.model_dump(mode="json"),
            baseline=chat.last_message_id if request.mode == "incremental" else 0,
            status="queued",
        )

    async def start_all(self, account_id: int) -> dict:
        async with self.control:
            if self.telegram.authorized()[0].id != account_id:
                raise HTTPException(409, "Аккаунт сменился.")
            async with self.db.sessions.begin() as session:
                partial = await session.scalars(
                    select(Job)
                    .join(Chat)
                    .where(
                        Chat.account_id == account_id,
                        Chat.available.is_(True),
                        Chat.history_complete.is_(False),
                        Job.status.in_(WORKING),
                        or_(
                            Job.mode.in_(("latest", "period")),
                            (Job.mode == "incremental") & (Job.baseline > 0),
                        ),
                    )
                )
                follow_up = 0
                for job in partial:
                    if not job.options.get("finish_history"):
                        job.options = {**job.options, "finish_history": True}
                        follow_up += 1
                active = select(Job.id).where(Job.chat_id == Chat.id, Job.status.in_(OPEN)).exists()
                chats = await session.scalars(
                    select(Chat)
                    .where(
                        Chat.account_id == account_id,
                        Chat.available.is_(True),
                        Chat.history_complete.is_(False),
                        ~active,
                    )
                    .order_by(Chat.favorite.desc(), Chat.archived, Chat.id)
                )
                jobs = [self.new_job(chat, IndexRequest()) for chat in chats]
                session.add_all(jobs)
            for job in jobs:
                self.spawn(job.id)
            return {"queued": len(jobs) + follow_up}

    async def queue_status(self, account_id: int) -> dict:
        visible = (Chat.account_id == account_id, Chat.available.is_(True))
        async with self.db.sessions() as session:
            counts = (
                await session.execute(
                    select(
                        Chat.indexing_status,
                        func.count().label("total"),
                        func.count().filter(Chat.history_complete.is_(True)).label("complete"),
                    )
                    .where(*visible)
                    .group_by(Chat.indexing_status)
                )
            ).all()
            current = (
                await session.execute(
                    select(Chat.title, Job)
                    .select_from(Job)
                    .join(Chat, Job.chat_id == Chat.id)
                    .where(
                        *visible,
                        Job.status.in_(("running", "waiting")),
                    )
                    .order_by(Job.id)
                    .limit(1)
                )
            ).one_or_none()
        return {
            "total": sum(row.total for row in counts),
            "complete": sum(row.complete for row in counts),
            "statuses": {row.indexing_status: row.total for row in counts},
            "current": {"title": current[0], **job_info(current[1])} if current else None,
        }

    async def start(self, account_id: int, chat_id: int, request: IndexRequest) -> dict:
        async with self.control:
            async with self.db.sessions.begin() as session:
                chat = await owned_chat(session, account_id, chat_id)
                existing = await session.scalar(
                    select(Job)
                    .where(
                        Job.chat_id == chat.id,
                        Job.status.in_(OPEN),
                    )
                    .order_by(Job.id.desc())
                    .limit(1)
                )
                if existing:
                    return job_info(existing)
                job = self.new_job(chat, request)
                session.add(job)
                await session.flush()
            self.spawn(job.id)
            return job_info(job)

    async def owned_job(self, session, account_id: int, job_id: int) -> Job:
        job = await session.scalar(
            select(Job)
            .join(Chat)
            .where(
                Job.id == job_id,
                Chat.account_id == account_id,
                Chat.available.is_(True),
            )
        )
        if job is None:
            raise HTTPException(404, "Задача не найдена.")
        return job

    @staticmethod
    def change_job(job: Job, chat: Chat, action: str) -> None:
        job.status = {"pause": "paused", "resume": "queued", "cancel": "cancelled"}[action]
        job.finished_at = now() if action == "cancel" else None
        job.error_message = None
        chat.indexing_status = job.status

    async def operate_queue(self, account_id: int, action: str) -> int:
        async with self.control:
            if self.telegram.authorized()[0].id != account_id:
                raise HTTPException(409, "Аккаунт сменился.")
            allowed = {"pause": WORKING, "resume": {"paused"}, "cancel": OPEN}
            query = (
                select(Job, Chat)
                .join(Chat, Job.chat_id == Chat.id)
                .where(Job.status.in_(allowed[action]), Chat.account_id == account_id)
                .order_by(Job.id)
            )
            if action == "resume":
                query = query.where(Chat.available.is_(True))
            else:
                async with self.db.sessions() as session:
                    job_ids = (await session.scalars(query.with_only_columns(Job.id))).all()
                await self.stop_tasks(job_ids)
            async with self.db.sessions.begin() as session:
                jobs = (await session.execute(query)).all()
                for job, chat in jobs:
                    self.change_job(job, chat, action)
            if action == "resume":
                for job, _ in jobs:
                    self.spawn(job.id)
            return len(jobs)

    async def operate(self, account_id: int, job_id: int, action: str) -> dict:
        async with self.control:
            async with self.db.sessions() as session:
                job = await self.owned_job(session, account_id, job_id)
                allowed = {
                    "pause": WORKING,
                    "resume": {"paused", "error"},
                    "cancel": OPEN | {"error"},
                }
                if job.status not in allowed[action]:
                    raise HTTPException(409, "Действие недоступно в текущем состоянии.")
            if action != "resume":
                await self.stop_tasks([job_id])
            async with self.db.sessions.begin() as session:
                job = await self.owned_job(session, account_id, job_id)
                if job.status not in allowed[action]:
                    raise HTTPException(409, "Состояние задачи уже изменилось.")
                chat = await session.get(Chat, job.chat_id)
                if action == "resume":
                    competing = await session.scalar(
                        select(Job.id)
                        .where(
                            Job.chat_id == job.chat_id,
                            Job.id != job.id,
                            Job.status.in_(OPEN),
                        )
                        .limit(1)
                    )
                    if competing:
                        raise HTTPException(409, "В чате уже есть другая незавершённая задача.")
                self.change_job(job, chat, action)
            if action == "resume":
                self.spawn(job_id)
            return job_info(job)

    async def stop_tasks(self, job_ids: Iterable[int]) -> None:
        tasks = []
        for job_id in job_ids:
            task = self.tasks.pop(job_id, None)
            if task and task is not asyncio.current_task():
                task.cancel()
                tasks.append(task)
        await asyncio.gather(*tasks, return_exceptions=True)

    async def stop(self) -> None:
        async with self.control:
            await self.stop_tasks(list(self.tasks))

    async def run(self, job_id: int) -> None:
        failures = 0

        def reset_failures():
            nonlocal failures
            failures = 0

        try:
            async with self.gate:
                while True:
                    try:
                        await self.scan(job_id, reset_failures)
                        return
                    except errors.FloodWaitError as error:
                        await self.mark(job_id, "waiting", explain(error), retry=error.seconds)
                    except REVOKED as error:
                        await self.mark(job_id, "error", explain(error))
                        async with self.telegram.lock:
                            await self.telegram.invalidate()
                        return
                    except NETWORK as error:
                        failures += 1
                        if failures > 3:
                            await self.mark(job_id, "error", explain(error))
                            return
                        await self.mark(job_id, "waiting", explain(error), retry=2**failures)
                    except Exception as error:
                        await self.mark(job_id, "error", explain(error))
                        return
        finally:
            if self.tasks.get(job_id) is asyncio.current_task():
                self.tasks.pop(job_id, None)

    async def mark(
        self, job_id: int, status: str, error: str | None = None, retry: int | None = None
    ) -> None:
        async with self.db.sessions.begin() as session:
            job = await session.get(Job, job_id)
            chat = await session.get(Chat, job.chat_id)
            job.status = chat.indexing_status = status
            job.error_message = error
            job.retry_at = iso_date(datetime.now(UTC) + timedelta(seconds=retry)) if retry else None
            if status == "error":
                job.finished_at = now()

    async def scan(self, job_id: int, after_checkpoint: Callable[[], None]) -> None:
        account, client = self.telegram.authorized()
        async with self.db.sessions() as session:
            job = await self.owned_job(session, account.id, job_id)
            chat = await owned_chat(session, account.id, job.chat_id)
        if job.retry_at:
            wait = (datetime.fromisoformat(job.retry_at) - datetime.now(UTC)).total_seconds()
            if wait > 0:
                await asyncio.sleep(wait)
        request = IndexRequest.model_validate(job.options)
        await self.mark(job_id, "running")
        if job.mode in {"full", "latest"} and job.total_messages is None:
            summary = await client.get_messages(chat.telegram_chat_id, limit=0)
            total = getattr(summary, "total", None)
            if total is not None:
                async with self.db.sessions.begin() as session:
                    stored = await session.get(Job, job_id)
                    stored.total_messages = (
                        min(total, request.limit) if job.mode == "latest" else total
                    )
        since = iso_date(request.since) if job.mode == "period" else None
        options = {
            "offset_id": job.last_processed_message_id,
            "min_id": job.baseline,
            "limit": max(0, request.limit - job.processed_messages)
            if job.mode == "latest"
            else None,
            "wait_time": 1,
        }
        if job.mode == "period" and not job.last_processed_message_id:
            options["offset_date"] = datetime.fromisoformat(iso_date(request.until))
        messages = []
        items = []
        async for message in client.iter_messages(chat.telegram_chat_id, **options):
            if since and iso_date(message.date) < since:
                break
            messages.append(message.id)
            item = metadata(message, forum=chat.forum)
            if item:
                items.append(item)
            if len(messages) == PAGE:
                await self.checkpoint(job_id, chat, messages, items)
                after_checkpoint()
                messages, items = [], []
        if messages:
            await self.checkpoint(job_id, chat, messages, items)
            after_checkpoint()
        await self.complete(job_id)

    async def checkpoint(
        self, job_id: int, chat: Chat, messages: list[int], items: list[dict]
    ) -> None:
        if self.telegram.authorized()[0].id != chat.account_id:
            raise HTTPException(409, "Аккаунт сменился.")
        async with self.db.sessions.begin() as session:
            job = await session.get(Job, job_id)
            saved = await store_media(session, chat, items, job_id, since=job.started_at)
            job.processed_messages += len(messages)
            job.discovered_media += len(items)
            job.saved_media += saved
            job.last_processed_message_id = messages[-1]
            job.newest_message_id = max(job.newest_message_id, messages[0])

    async def complete(self, job_id: int) -> None:
        async with self.control:
            successor = None
            async with self.db.sessions.begin() as session:
                job = await session.get(Job, job_id)
                chat = await session.get(Chat, job.chat_id)
                covers_all = job.mode == "full" or (job.mode == "incremental" and job.baseline == 0)
                if covers_all:
                    await session.execute(
                        update(Media)
                        .where(
                            Media.chat_id == chat.id,
                            Media.is_deleted.is_(False),
                            Media.updated_at <= job.started_at,
                            or_(Media.last_seen_job_id.is_(None), Media.last_seen_job_id != job.id),
                        )
                        .values(is_deleted=True, updated_at=now())
                    )
                    chat.history_complete = True
                    chat.indexed_messages_count = job.processed_messages
                elif job.mode == "incremental":
                    chat.indexed_messages_count += job.processed_messages
                else:
                    chat.indexed_messages_count = max(
                        chat.indexed_messages_count, job.processed_messages
                    )
                if job.mode in {"full", "incremental"} or (
                    job.mode == "latest" and chat.last_message_id == 0
                ):
                    chat.last_message_id = max(chat.last_message_id, job.newest_message_id)
                job.status = chat.indexing_status = "done"
                job.finished_at = chat.last_sync_at = now()
                if job.options.get("finish_history") and not chat.history_complete:
                    successor = self.new_job(chat, IndexRequest())
                    session.add(successor)
            if successor is not None:
                self.spawn(successor.id)
