import os

import pytest
from telethon import TelegramClient

from app.config import Config
from app.db import Database
from app.metadata import metadata
from app.telegram import Telegram


@pytest.mark.telegram
async def test_live_read_only_session():
    if os.getenv("TMB_TEST_LIVE") != "1":
        pytest.skip("Опциональная проверка с личной Telegram-сессией.")
    cfg = Config()
    stored = Telegram(cfg, Database(cfg.data_dir / "index.sqlite3"))
    credentials = stored.stored_credentials()
    if not credentials or not stored.session_path.is_file():
        pytest.fail("Для проверки нужна действующая локальная сессия Telegram.")
    client = TelegramClient(str(stored.session_path), *credentials, flood_sleep_threshold=0)
    await client.connect()
    try:
        user = await client.get_me()
        assert user and user.is_self
        dialogs = await client.get_dialogs(limit=3)
        assert dialogs, "Для проверки нужен хотя бы один диалог."
        async for item in client.iter_messages(dialogs[0].input_entity, limit=15):
            values = metadata(item, forum=bool(getattr(dialogs[0].entity, "forum", False)))
            assert values is None or values["message_id"] == item.id
    finally:
        await client.disconnect()
        await stored.db.engine.dispose()
