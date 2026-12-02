import asyncio
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from telethon import errors

from .db import Database, PreviewQueueState, fields
from .indexing import WORKING, Indexer
from .local_analysis import PreviewIndexer
from .metadata import iso_date
from .telegram import NETWORK, REVOKED, explain


class PreviewQueue:
    def __init__(self, db: Database, indexer: Indexer, previews: PreviewIndexer):
        self.db = db
        self.indexer = indexer
        self.previews = previews
        self.control = asyncio.Lock()
        self.tasks: dict[int, asyncio.Task] = {}

    async def state(self, account_id: int) -> PreviewQueueState | None:
        async with self.db.sessions() as session:
            return await session.get(PreviewQueueState, account_id)

    async def status(self, account_id: int) -> dict | None:
        state = await self.state(account_id)
        if state:
            return fields(state, "account_id", "cursor", "pending_media_id")
        return None

    def spawn(self, account_id: int) -> None:
        task = self.tasks.get(account_id)
        if task is None or task.done():
            self.tasks[account_id] = asyncio.create_task(self.run(account_id))

    async def start(self, account_id: int) -> None:
        async with self.control:
            self.previews.files.check_account(account_id)
            async with self.db.sessions.begin() as session:
                state = await session.get(PreviewQueueState, account_id)
                if state is None:
                    session.add(PreviewQueueState(account_id=account_id, status="queued"))
                elif state.status == "paused":
                    state.status = "queued"
                elif state.status not in WORKING:
                    state.status = "queued"
                    state.cursor = state.indexed = state.skipped = state.failed = 0
                    state.pending_media_id = state.retry_at = state.error = None
            self.spawn(account_id)

    async def restore(self, account_id: int) -> None:
        async with self.control:
            state = await self.state(account_id)
            if state and state.status in WORKING:
                self.spawn(account_id)

    async def cancel_task(self, account_id: int) -> None:
        task = self.tasks.pop(account_id, None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def operate(self, account_id: int, action: str) -> bool:
        async with self.control:
            self.previews.files.check_account(account_id)
            if action != "resume":
                await self.cancel_task(account_id)
            allowed = {"pause": WORKING, "resume": {"paused"}, "cancel": WORKING | {"paused"}}
            async with self.db.sessions.begin() as session:
                state = await session.get(PreviewQueueState, account_id)
                if not state or state.status not in allowed[action]:
                    return False
                state.status = {"pause": "paused", "resume": "queued", "cancel": "cancelled"}[
                    action
                ]
                if action == "cancel":
                    state.pending_media_id = state.retry_at = state.error = None
            if action == "resume":
                self.spawn(account_id)
            return True

    async def stop(self) -> None:
        async with self.control:
            for account_id in list(self.tasks):
                await self.cancel_task(account_id)

    async def set_state(self, account_id: int, **changes) -> None:
        async with self.db.sessions.begin() as session:
            state = await session.get(PreviewQueueState, account_id)
            for field, value in changes.items():
                setattr(state, field, value)

    async def run(self, account_id: int) -> None:
        failures = 0
        try:
            while True:
                account = self.indexer.telegram.account
                if account is None or account.id != account_id:
                    return
                state = await self.state(account_id)
                if state.status not in WORKING:
                    return
                if state.retry_at:
                    delay = (
                        datetime.fromisoformat(state.retry_at) - datetime.now(UTC)
                    ).total_seconds()
                    if delay > 0:
                        await asyncio.sleep(delay)
                if self.indexer.gate.locked():
                    await self.set_state(account_id, status="queued", retry_at=None)
                try:
                    async with self.indexer.gate:
                        media_id = state.pending_media_id or await self.previews.next_id(
                            account_id, state.cursor
                        )
                        if media_id is None:
                            await self.set_state(account_id, status="done", retry_at=None)
                            return
                        await self.set_state(
                            account_id,
                            status="running",
                            pending_media_id=media_id,
                            retry_at=None,
                            error=None if state.retry_at else state.error,
                        )
                        try:
                            indexed = await self.previews.process(account_id, media_id)
                        except HTTPException as error:
                            if error.status_code not in {403, 404, 409, 422}:
                                raise
                            await self.set_state(
                                account_id,
                                cursor=media_id,
                                pending_media_id=None,
                                failed=state.failed + 1,
                                error=explain(error),
                            )
                        else:
                            await self.set_state(
                                account_id,
                                cursor=media_id,
                                pending_media_id=None,
                                indexed=state.indexed + int(indexed),
                                skipped=state.skipped + int(not indexed),
                            )
                    failures = 0
                    await asyncio.sleep(0.3)
                except errors.FloodWaitError as error:
                    await self.wait(account_id, error, error.seconds)
                except NETWORK as error:
                    failures += 1
                    if failures >= 4:
                        raise
                    await self.wait(account_id, error, 2**failures)
        except REVOKED as error:
            # Keep the current item for the next authorized session.
            await self.set_state(account_id, status="queued", error=explain(error))
            async with self.indexer.telegram.lock:
                await self.indexer.telegram.invalidate()
        except HTTPException as error:
            if error.status_code != 401:
                await self.set_state(account_id, status="error", error=explain(error))
        except Exception as error:
            await self.set_state(account_id, status="error", error=explain(error))
        finally:
            if self.tasks.get(account_id) is asyncio.current_task():
                self.tasks.pop(account_id, None)

    async def wait(self, account_id: int, error: Exception, seconds: int) -> None:
        await self.set_state(
            account_id,
            status="waiting",
            error=explain(error),
            retry_at=iso_date(datetime.now(UTC) + timedelta(seconds=seconds)),
        )
