import asyncio
import json
import re
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from time import monotonic

from fastapi import HTTPException
from sqlalchemy.dialects.sqlite import insert
from telethon import TelegramClient, errors, utils

from .config import Config
from .db import Account, Database, fields, now

REVOKED = (
    errors.AuthKeyUnregisteredError,
    errors.AuthKeyNotFound,
    errors.AuthKeyDuplicatedError,
    errors.SessionRevokedError,
    errors.SessionExpiredError,
)
NETWORK = (OSError, TimeoutError, errors.ServerError)
SESSION_SIDECARS = ("-journal", "-shm", "-wal")


def explain(error: Exception) -> str:
    if isinstance(error, errors.FloodWaitError):
        return f"Telegram ограничил запросы. Повтор возможен через {error.seconds} сек."
    translations = (
        (REVOKED, "Сессия Telegram недействительна. Войдите заново."),
        (errors.PhoneCodeInvalidError, "Неверный код подтверждения."),
        (errors.PhoneCodeExpiredError, "Код истёк. Запросите новый код."),
        (errors.PasswordHashInvalidError, "Неверный пароль двухфакторной аутентификации."),
        (errors.PhoneNumberInvalidError, "Неверный номер телефона."),
        (errors.ApiIdInvalidError, "Telegram отклонил API_ID или API_HASH."),
        (errors.PhoneNumberBannedError, "Telegram ограничил доступ для этого номера."),
        (NETWORK, "Не удалось соединиться с Telegram. Проверьте сеть."),
    )
    for kind, message in translations:
        if isinstance(error, kind):
            return message
    if isinstance(error, HTTPException):
        return str(error.detail)
    return f"Telegram не завершил операцию ({type(error).__name__})."


class Telegram:
    def __init__(self, config: Config, db: Database, factory: Callable = TelegramClient):
        self.config = config
        self.db = db
        self.factory = factory
        self.client = None
        self.account: Account | None = None
        self.credentials: tuple[int, str] | None = None
        self.pending: tuple[str, str] | None = None
        self.waiting_password = False
        self.lock = asyncio.Lock()
        self.last_check = -float("inf")
        self.startup_error: str | None = None
        self.bind_events: Callable | None = None

    @property
    def credentials_file(self) -> Path:
        return self.config.data_dir / "sessions" / "credentials.json"

    @property
    def session_path(self) -> Path:
        return self.config.data_dir / "sessions" / "telegram.session"

    def stored_credentials(self) -> tuple[int, str] | None:
        if self.credentials_file.is_file():
            try:
                self.credentials_file.chmod(0o600)
                values = json.loads(self.credentials_file.read_text(encoding="utf-8"))
                return int(values["api_id"]), str(values["api_hash"])
            except (OSError, KeyError, TypeError, ValueError):
                self.startup_error = (
                    "Сохранённые ключи повреждены. Введите API ID и API Hash заново."
                )
        if self.config.api_id and self.config.api_hash:
            return self.config.api_id, self.config.api_hash.get_secret_value()
        return None

    def save_credentials(self) -> None:
        api_id, api_hash = self.credentials
        if (
            api_id == self.config.api_id
            and self.config.api_hash
            and api_hash == self.config.api_hash.get_secret_value()
        ):
            self.credentials_file.unlink(missing_ok=True)
            return
        temp = self.credentials_file.with_suffix(".tmp")
        temp.touch(mode=0o600, exist_ok=True)
        temp.chmod(0o600)
        temp.write_text(json.dumps({"api_id": api_id, "api_hash": api_hash}), encoding="utf-8")
        temp.replace(self.credentials_file)

    async def connect(self, credentials: tuple[int, str]):
        if self.client is not None and self.credentials != credentials:
            await self.disconnect()
        if self.client is None:
            session_path = self.session_path
            session_path.touch(mode=0o600)
            session_path.chmod(0o600)
            for suffix in SESSION_SIDECARS:
                with suppress(FileNotFoundError):
                    session_path.with_name(session_path.name + suffix).chmod(0o600)
            self.client = self.factory(
                str(session_path),
                *credentials,
                flood_sleep_threshold=0,
                request_retries=2,
                connection_retries=1,
                timeout=8,
                receive_updates=True,
            )
            self.credentials = credentials
            if self.bind_events is not None:
                self.bind_events(self.client)
        if not self.client.is_connected():
            async with asyncio.timeout(15):
                await self.client.connect()
        return self.client

    async def activate(self, user) -> None:
        restored = self.account is None
        values = {
            "telegram_user_id": user.id,
            "username": user.username,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "updated_at": now(),
        }
        statement = insert(Account).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[Account.telegram_user_id], set_=values
        ).returning(Account)
        async with self.db.sessions.begin() as session:
            self.account = await session.scalar(statement)
        self.pending = None
        self.waiting_password = False
        self.startup_error = None
        self.last_check = monotonic()
        if restored:
            await self.client.catch_up()

    async def status(self) -> dict:
        async with self.lock:
            if not self.pending and monotonic() - self.last_check >= 30:
                self.last_check = monotonic()
                try:
                    credentials = self.stored_credentials()
                    if credentials and (self.session_path.exists() or self.client):
                        client = await self.connect(credentials)
                        async with asyncio.timeout(12):
                            user = await client.get_me()
                        if user:
                            await self.activate(user)
                        else:
                            await self.invalidate()
                            self.startup_error = (
                                "Сессия Telegram не авторизована. Запросите новый код."
                            )
                except REVOKED:
                    await self.invalidate()
                    self.startup_error = "Сессия Telegram недействительна. Войдите заново."
                except (*NETWORK, errors.RPCError, ValueError) as error:
                    self.startup_error = explain(error)
            return self.snapshot()

    def snapshot(self) -> dict:
        return {
            "state": "authorized"
            if self.account
            else ("password" if self.waiting_password else "code" if self.pending else "phone"),
            "configured": bool(self.credentials or self.stored_credentials()),
            "account": fields(self.account) if self.account else None,
            "error": self.startup_error,
        }

    async def send_code(self, phone: str, api_id: int | None, api_hash: str | None) -> dict:
        async with self.lock:
            if self.account:
                raise HTTPException(409, "Сначала выйдите из текущего аккаунта.")
            if bool(api_id) != bool(api_hash):
                raise HTTPException(422, "Укажите API_ID и API_HASH вместе.")
            if api_hash and not re.fullmatch(r"[a-fA-F0-9]{32}", api_hash):
                raise HTTPException(422, "API_HASH должен содержать 32 шестнадцатеричных символа.")
            credentials = (
                (api_id, api_hash)
                if api_id and api_hash
                else (self.credentials or self.stored_credentials())
            )
            if not credentials:
                raise HTTPException(422, "Укажите API_ID и API_HASH.")
            normalized = utils.parse_phone(phone)
            if not normalized:
                raise HTTPException(422, "Введите номер с кодом страны.")
            client = await self.connect(credentials)
            async with asyncio.timeout(20):
                sent = await client.send_code_request(normalized)
            self.pending = (normalized, sent.phone_code_hash)
            self.waiting_password = False
            self.startup_error = None
            return self.snapshot()

    async def verify_code(self, code: str) -> dict:
        async with self.lock:
            if not self.pending or self.waiting_password or self.account:
                raise HTTPException(409, "Сначала запросите код.")
            phone, code_hash = self.pending
            try:
                async with asyncio.timeout(20):
                    user = await self.client.sign_in(
                        phone=phone, code=code, phone_code_hash=code_hash
                    )
            except errors.SessionPasswordNeededError:
                self.waiting_password = True
                return self.snapshot()
            self.save_credentials()
            await self.activate(user)
            return self.snapshot()

    async def verify_password(self, password: str) -> dict:
        async with self.lock:
            if not self.waiting_password or self.account:
                raise HTTPException(409, "Telegram пока не запрашивал пароль.")
            async with asyncio.timeout(20):
                user = await self.client.sign_in(password=password)
            self.save_credentials()
            await self.activate(user)
            return self.snapshot()

    def authorized(self) -> tuple[Account, TelegramClient]:
        if self.account is None or self.client is None:
            raise HTTPException(401, "Войдите в Telegram.")
        return self.account, self.client

    async def disconnect(self) -> None:
        if self.client is not None:
            await self.client.disconnect()
        self.client = None
        self.credentials = None

    async def invalidate(self) -> None:
        self.account = None
        self.pending = None
        self.waiting_password = False
        await self.disconnect()
        for suffix in ("", *SESSION_SIDECARS):
            self.session_path.with_name(self.session_path.name + suffix).unlink(missing_ok=True)

    async def logout(self) -> None:
        async with self.lock:
            if self.account and self.client:
                async with asyncio.timeout(15):
                    await self.client.log_out()
            await self.invalidate()
            self.startup_error = None
