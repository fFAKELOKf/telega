import asyncio
from datetime import UTC, datetime
from itertools import batched

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert
from telethon import functions, types, utils

from .db import Chat, Database
from .telegram import Telegram


async def owned_chat(session, account_id: int, chat_id: int) -> Chat:
    chat = await session.scalar(
        select(Chat).where(
            Chat.id == chat_id, Chat.account_id == account_id, Chat.available.is_(True)
        )
    )
    if chat is None:
        raise HTTPException(404, "Чат не найден.")
    return chat


def classify(entity) -> str:
    if isinstance(entity, types.User):
        return "saved" if entity.is_self else "private"
    if isinstance(entity, types.Chat):
        return "group"
    if getattr(entity, "broadcast", False):
        return "channel"
    return "supergroup"


class Chats:
    def __init__(self, db: Database, telegram: Telegram):
        self.db = db
        self.telegram = telegram
        self.lock = asyncio.Lock()

    async def refresh(self) -> None:
        async with self.lock:
            account, client = self.telegram.authorized()
            dialogs = []
            async for dialog in client.iter_dialogs():
                entity = dialog.entity
                if not isinstance(entity, (types.User, types.Chat, types.Channel)):
                    continue
                if getattr(entity, "left", False) or getattr(entity, "deactivated", False):
                    continue
                dialogs.append(
                    {
                        "account_id": account.id,
                        "telegram_chat_id": dialog.id,
                        "title": dialog.name or "Без названия",
                        "username": getattr(entity, "username", None),
                        "chat_type": classify(entity),
                        "archived": bool(dialog.archived),
                        "forum": bool(getattr(entity, "forum", False)),
                        "protected": bool(getattr(entity, "noforwards", False)),
                        "available": True,
                    }
                )
            if self.telegram.authorized()[0].id != account.id:
                raise HTTPException(409, "Аккаунт сменился.")
            async with self.db.sessions.begin() as session:
                present = {values["telegram_chat_id"] for values in dialogs}
                known = await session.execute(
                    select(Chat.id, Chat.telegram_chat_id).where(
                        Chat.account_id == account.id, Chat.available.is_(True)
                    )
                )
                missing = (row.id for row in known if row.telegram_chat_id not in present)
                for ids in batched(missing, 500):
                    await session.execute(
                        update(Chat).where(Chat.id.in_(ids)).values(available=False)
                    )
                for values in dialogs:
                    query = insert(Chat).values(**values)
                    await session.execute(
                        query.on_conflict_do_update(
                            index_elements=[Chat.account_id, Chat.telegram_chat_id], set_=values
                        )
                    )

    async def topics(
        self,
        chat: Chat,
        search: str,
        offset_topic: int,
        offset_id: int,
        offset_date: datetime | None,
    ) -> dict:
        if not chat.forum:
            return {"items": [], "next": None}
        _, client = self.telegram.authorized()
        response = await client(
            functions.messages.GetForumTopicsRequest(
                peer=await client.get_input_entity(chat.telegram_chat_id),
                q=search or None,
                offset_date=offset_date,
                offset_id=offset_id,
                offset_topic=offset_topic,
                limit=50,
            )
        )
        items = [
            {"id": topic.id, "title": topic.title}
            for topic in response.topics
            if isinstance(topic, types.ForumTopic)
        ]
        last = next(
            (topic for topic in reversed(response.topics) if isinstance(topic, types.ForumTopic)),
            None,
        )
        message_dates = {
            message.id: message.date for message in response.messages if hasattr(message, "date")
        }
        cursor = None
        if last and len(response.topics) >= 50:
            cursor = {
                "offset_topic": last.id,
                "offset_id": last.top_message,
                "offset_date": (message_dates.get(last.top_message) or last.date)
                .astimezone(UTC)
                .isoformat(),
            }
        return {"items": items, "next": cursor}


def message_link(chat: Chat, message_id: int, topic_id: int | None = None) -> str | None:
    if chat.chat_type not in {"channel", "supergroup"}:
        return None
    channel_id, _ = utils.resolve_id(chat.telegram_chat_id)
    path = chat.username or f"c/{channel_id}"
    thread = f"/{topic_id}" if topic_id and topic_id != message_id else ""
    return f"https://t.me/{path}{thread}/{message_id}"
