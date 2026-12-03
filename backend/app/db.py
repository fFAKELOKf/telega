from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import (
    BigInteger,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    case,
    event,
    literal_column,
    text,
)
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import JSON

from .visual import visual_distance

BACKEND = Path(__file__).resolve().parents[1]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    username: Mapped[str | None]
    first_name: Mapped[str | None]
    last_name: Mapped[str | None]
    created_at: Mapped[str] = mapped_column(default=now)
    updated_at: Mapped[str] = mapped_column(default=now, onupdate=now)


class Chat(Base):
    __tablename__ = "chats"
    __table_args__ = (UniqueConstraint("account_id", "telegram_chat_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str]
    username: Mapped[str | None]
    chat_type: Mapped[str]
    avatar_path: Mapped[str | None]
    available: Mapped[bool] = mapped_column(default=True)
    archived: Mapped[bool] = mapped_column(default=False)
    favorite: Mapped[bool] = mapped_column(default=False)
    forum: Mapped[bool] = mapped_column(default=False)
    protected: Mapped[bool] = mapped_column(default=False)
    last_message_id: Mapped[int] = mapped_column(default=0)
    last_sync_at: Mapped[str | None]
    indexing_status: Mapped[str] = mapped_column(default="idle")
    indexed_messages_count: Mapped[int] = mapped_column(default=0)
    media_count: Mapped[int] = mapped_column(default=0)
    history_complete: Mapped[bool] = mapped_column(default=False)


class Media(Base):
    __tablename__ = "media"
    __table_args__ = (
        UniqueConstraint("chat_id", "message_id"),
        Index("ix_media_chat_date", "chat_id", "is_deleted", "message_date", "id"),
        Index("ix_media_chat_duration", "chat_id", "is_deleted", "duration", "id"),
        Index("ix_media_chat_size", "chat_id", "is_deleted", "file_size", "id"),
        Index("ix_media_chat_type", "chat_id", "is_deleted", "media_type", "id"),
        Index("ix_media_account_message", "account_id", "message_id"),
        Index("ix_media_account_duration", "account_id", "is_deleted", "duration", "id", "chat_id"),
        Index("ix_media_account_date", "account_id", "is_deleted", "message_date", "id", "chat_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id"))
    message_id: Mapped[int]
    sender_id: Mapped[int | None] = mapped_column(BigInteger)
    sender_name: Mapped[str | None]
    topic_id: Mapped[int | None]
    media_type: Mapped[str]
    telegram_document_id: Mapped[int | None] = mapped_column(BigInteger)
    file_name: Mapped[str | None]
    file_size: Mapped[int | None] = mapped_column(BigInteger)
    duration: Mapped[float | None]
    width: Mapped[int | None]
    height: Mapped[int | None]
    mime_type: Mapped[str | None]
    extension: Mapped[str | None]
    caption: Mapped[str | None]
    message_text: Mapped[str | None]
    message_date: Mapped[str]
    thumbnail_available: Mapped[bool] = mapped_column(default=False)
    thumbnail_path: Mapped[str | None]
    local_file_path: Mapped[str | None]
    document_attributes: Mapped[list[dict]] = mapped_column(JSON, default=list)
    protected: Mapped[bool] = mapped_column(default=False)
    indexed_at: Mapped[str] = mapped_column(default=now)
    updated_at: Mapped[str] = mapped_column(default=now, onupdate=now)
    last_seen_job_id: Mapped[int | None]
    is_deleted: Mapped[bool] = mapped_column(default=False)


def attachment_kind(media):
    # Native Telegram photos have JPG as the extension and lack a document filename.
    # SQLite can match the expression index only when the discriminator uses SQL literals.
    return case(
        (
            (media.media_type == literal_column("'photo'"))
            & media.file_name.is_(None)
            & (media.extension == literal_column("'jpg'")),
            literal_column("1"),
        ),
        else_=literal_column("0"),
    )


Index(
    "ix_media_account_attachment",
    Media.account_id,
    Media.is_deleted,
    Media.telegram_document_id,
    attachment_kind(Media),
    Media.chat_id,
)


class LocalAnalysis(Base):
    __tablename__ = "local_analysis"

    media_id: Mapped[int] = mapped_column(
        ForeignKey("media.id", ondelete="CASCADE"), primary_key=True
    )
    file_key: Mapped[str]
    kind: Mapped[str]
    recognized_text: Mapped[str | None] = mapped_column(Text)


class PreviewAnalysis(Base):
    __tablename__ = "preview_analysis"

    media_id: Mapped[int] = mapped_column(
        ForeignKey("media.id", ondelete="CASCADE"), primary_key=True
    )
    file_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str]
    fingerprint: Mapped[str | None] = mapped_column(Text)


class PreviewQueueState(Base):
    __tablename__ = "preview_queue"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str]
    cursor: Mapped[int] = mapped_column(default=0)
    pending_media_id: Mapped[int | None]
    indexed: Mapped[int] = mapped_column(default=0)
    skipped: Mapped[int] = mapped_column(default=0)
    failed: Mapped[int] = mapped_column(default=0)
    retry_at: Mapped[str | None]
    error: Mapped[str | None] = mapped_column(Text)


class Job(Base):
    __tablename__ = "indexing_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id"), index=True)
    mode: Mapped[str]
    status: Mapped[str]
    options: Mapped[dict] = mapped_column(JSON)
    processed_messages: Mapped[int] = mapped_column(default=0)
    discovered_media: Mapped[int] = mapped_column(default=0)
    saved_media: Mapped[int] = mapped_column(default=0)
    last_processed_message_id: Mapped[int] = mapped_column(default=0)
    newest_message_id: Mapped[int] = mapped_column(default=0)
    total_messages: Mapped[int | None]
    baseline: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[str] = mapped_column(default=now)
    finished_at: Mapped[str | None]
    retry_at: Mapped[str | None]
    error_message: Mapped[str | None]


class CatalogRevision(Base):
    __tablename__ = "catalog_revisions"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    kind: Mapped[str] = mapped_column(primary_key=True)
    revision: Mapped[int]


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[str] = mapped_column(default=now, onupdate=now)


class Preset(Base):
    __tablename__ = "filter_presets"
    __table_args__ = (UniqueConstraint("account_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    name: Mapped[str]
    filters_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(default=now)


class Database:
    def __init__(self, path: Path):
        self.engine = create_async_engine(
            URL.create("sqlite+aiosqlite", database=str(path)), hide_parameters=True
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.fts = False

        @event.listens_for(self.engine.sync_engine, "connect")
        def configure(connection, record):
            connection.create_function(
                "unicode_fold", 1, lambda value: value.casefold() if value else value
            )
            connection.create_function("visual_distance", 2, visual_distance, deterministic=True)
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    async def migrate(self) -> None:
        cfg = AlembicConfig()
        cfg.set_main_option("script_location", str(BACKEND / "migrations"))

        def upgrade(connection):
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "head")

        async with self.engine.connect() as connection:
            await connection.exec_driver_sql("PRAGMA journal_mode=WAL")
            await connection.commit()
            await connection.run_sync(upgrade)
            await connection.commit()
            self.fts = bool(
                await connection.scalar(
                    text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_fts'")
                )
            )


def fields(model, *exclude: str) -> dict:
    return {
        col.key: getattr(model, col.key)
        for col in model.__table__.columns
        if col.key not in exclude
    }
