import asyncio
import json
from collections import OrderedDict

from sqlalchemy import select

from . import catalog
from .db import CatalogRevision, Chat, Database

CACHE_BYTES = 8 * 1024 * 1024
CACHE_PAGES = 64
CacheKey = tuple[int, int | None, str]
Revisions = tuple[tuple[str, int], ...]


class CatalogCache:
    def __init__(self, db: Database):
        self.db = db
        self.entries: OrderedDict[CacheKey, tuple[Revisions, bytes]] = OrderedDict()
        self.size = 0
        self.generation = 0
        self.locks = [asyncio.Lock() for _ in range(32)]

    async def revisions(self, account_id: int, filters: catalog.PageFilters) -> Revisions:
        kinds = ["media"]
        if filters.q.strip() or filters.recognized_only:
            kinds.append("text")
        if isinstance(filters, catalog.LibraryFilters) and filters.similar_to is not None:
            kinds.append("preview")
        async with self.db.sessions() as session:
            rows = await session.execute(
                select(CatalogRevision.kind, CatalogRevision.revision)
                .where(CatalogRevision.account_id == account_id, CatalogRevision.kind.in_(kinds))
                .order_by(CatalogRevision.kind)
            )
            return tuple((row.kind, row.revision) for row in rows)

    async def page(
        self,
        account_id: int,
        filters: catalog.PageFilters,
        chat: Chat | None = None,
    ) -> bytes:
        key = account_id, chat.id if chat is not None else None, filters.model_dump_json()
        async with self.locks[hash(key) % len(self.locks)]:
            generation = self.generation
            version = await self.revisions(account_id, filters)
            entry = self.entries.get(key)
            if entry and entry[0] == version:
                self.entries.move_to_end(key)
                return entry[1]
            if entry:
                self.size -= len(self.entries.pop(key)[1])

            result = await catalog.page_media(self.db, account_id, filters, chat)
            payload = json.dumps(
                result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode("utf-8")
            # If a writer committed during the query, leave the result uncached.
            if (
                len(payload) <= CACHE_BYTES
                and await self.revisions(account_id, filters) == version
                and generation == self.generation
            ):
                self.entries[key] = version, payload
                self.size += len(payload)
                while self.size > CACHE_BYTES or len(self.entries) > CACHE_PAGES:
                    _, (_, removed) = self.entries.popitem(last=False)
                    self.size -= len(removed)
            return payload

    def clear(self) -> None:
        self.entries.clear()
        self.size = 0
        self.generation += 1
