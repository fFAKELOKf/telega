import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(), nullable=True),
        sa.Column("first_name", sa.String(), nullable=True),
        sa.Column("last_name", sa.String(), nullable=True),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("telegram_user_id"),
    )
    op.create_table(
        "settings",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "chats",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("telegram_chat_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("username", sa.String(), nullable=True),
        sa.Column("chat_type", sa.String(), nullable=False),
        sa.Column("avatar_path", sa.String(), nullable=True),
        sa.Column("available", sa.Boolean(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("favorite", sa.Boolean(), nullable=False),
        sa.Column("forum", sa.Boolean(), nullable=False),
        sa.Column("protected", sa.Boolean(), nullable=False),
        sa.Column("last_message_id", sa.Integer(), nullable=False),
        sa.Column("last_sync_at", sa.String(), nullable=True),
        sa.Column("indexing_status", sa.String(), nullable=False),
        sa.Column("indexed_messages_count", sa.Integer(), nullable=False),
        sa.Column("media_count", sa.Integer(), nullable=False),
        sa.Column("history_complete", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_id", "telegram_chat_id"),
    )
    op.create_index(op.f("ix_chats_account_id"), "chats", ["account_id"], unique=False)
    op.create_table(
        "filter_presets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("filters_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_id", "name"),
    )
    op.create_table(
        "indexing_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chat_id", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("processed_messages", sa.Integer(), nullable=False),
        sa.Column("discovered_media", sa.Integer(), nullable=False),
        sa.Column("saved_media", sa.Integer(), nullable=False),
        sa.Column("last_processed_message_id", sa.Integer(), nullable=False),
        sa.Column("newest_message_id", sa.Integer(), nullable=False),
        sa.Column("total_messages", sa.Integer(), nullable=True),
        sa.Column("baseline", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.String(), nullable=False),
        sa.Column("finished_at", sa.String(), nullable=True),
        sa.Column("retry_at", sa.String(), nullable=True),
        sa.Column("error_message", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["chat_id"],
            ["chats.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_indexing_jobs_chat_id"), "indexing_jobs", ["chat_id"], unique=False)
    op.create_table(
        "media",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("chat_id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("sender_id", sa.BigInteger(), nullable=True),
        sa.Column("sender_name", sa.String(), nullable=True),
        sa.Column("topic_id", sa.Integer(), nullable=True),
        sa.Column("media_type", sa.String(), nullable=False),
        sa.Column("telegram_document_id", sa.BigInteger(), nullable=True),
        sa.Column("file_name", sa.String(), nullable=True),
        sa.Column("file_size", sa.BigInteger(), nullable=True),
        sa.Column("duration", sa.Float(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("mime_type", sa.String(), nullable=True),
        sa.Column("extension", sa.String(), nullable=True),
        sa.Column("caption", sa.String(), nullable=True),
        sa.Column("message_text", sa.String(), nullable=True),
        sa.Column("message_date", sa.String(), nullable=False),
        sa.Column("thumbnail_available", sa.Boolean(), nullable=False),
        sa.Column("thumbnail_path", sa.String(), nullable=True),
        sa.Column("local_file_path", sa.String(), nullable=True),
        sa.Column("document_attributes", sa.JSON(), nullable=False),
        sa.Column("protected", sa.Boolean(), nullable=False),
        sa.Column("indexed_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.Column("last_seen_job_id", sa.Integer(), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["chat_id"],
            ["chats.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("chat_id", "message_id"),
    )
    op.create_index("ix_media_account_message", "media", ["account_id", "message_id"], unique=False)
    op.create_index(
        "ix_media_chat_date", "media", ["chat_id", "is_deleted", "message_date", "id"], unique=False
    )
    op.create_index(
        "ix_media_chat_duration", "media", ["chat_id", "is_deleted", "duration", "id"], unique=False
    )
    op.create_index(
        "ix_media_chat_size", "media", ["chat_id", "is_deleted", "file_size", "id"], unique=False
    )
    op.create_index(
        "ix_media_chat_type", "media", ["chat_id", "is_deleted", "media_type", "id"], unique=False
    )

    op.execute(
        "CREATE TRIGGER media_count_insert AFTER INSERT ON media WHEN new.is_deleted=0 "
        "BEGIN UPDATE chats SET media_count=media_count+1 WHERE id=new.chat_id; END"
    )
    op.execute(
        "CREATE TRIGGER media_count_update AFTER UPDATE OF is_deleted ON media "
        "WHEN old.is_deleted<>new.is_deleted BEGIN UPDATE chats "
        "SET media_count=media_count+old.is_deleted-new.is_deleted WHERE id=new.chat_id; END"
    )
    op.execute(
        "CREATE TRIGGER media_count_delete AFTER DELETE ON media WHEN old.is_deleted=0 "
        "BEGIN UPDATE chats SET media_count=media_count-1 WHERE id=old.chat_id; END"
    )
    try:
        op.execute(
            "CREATE VIRTUAL TABLE media_fts USING fts5("
            "file_name, caption, message_text, sender_name, content='media', content_rowid='id')"
        )
    except sa.exc.OperationalError as error:
        if "no such module: fts5" not in str(error):
            raise
    else:
        columns = "file_name, caption, message_text, sender_name"
        new = ", ".join(f"new.{column}" for column in columns.split(", "))
        old = ", ".join(f"old.{column}" for column in columns.split(", "))
        op.execute(
            "CREATE TRIGGER media_fts_insert AFTER INSERT ON media BEGIN "
            f"INSERT INTO media_fts(rowid, {columns}) VALUES (new.id, {new}); END"
        )
        delete = (
            f"INSERT INTO media_fts(media_fts, rowid, {columns}) VALUES ('delete', old.id, {old});"
        )
        op.execute(f"CREATE TRIGGER media_fts_delete AFTER DELETE ON media BEGIN {delete} END")
        changes = " OR ".join(f"old.{col} IS NOT new.{col}" for col in columns.split(", "))
        op.execute(
            f"CREATE TRIGGER media_fts_update AFTER UPDATE OF {columns} ON media "
            f"WHEN {changes} BEGIN {delete} "
            f"INSERT INTO media_fts(rowid, {columns}) VALUES (new.id, {new}); END"
        )


def downgrade():
    for prefix in ("media_fts", "media_count"):
        for trigger in ("insert", "delete", "update"):
            op.execute(f"DROP TRIGGER IF EXISTS {prefix}_{trigger}")
    op.execute("DROP TABLE IF EXISTS media_fts")
    op.drop_index("ix_media_chat_type", table_name="media")
    op.drop_index("ix_media_chat_size", table_name="media")
    op.drop_index("ix_media_chat_duration", table_name="media")
    op.drop_index("ix_media_chat_date", table_name="media")
    op.drop_index("ix_media_account_message", table_name="media")
    op.drop_table("media")
    op.drop_index(op.f("ix_indexing_jobs_chat_id"), table_name="indexing_jobs")
    op.drop_table("indexing_jobs")
    op.drop_table("filter_presets")
    op.drop_index(op.f("ix_chats_account_id"), table_name="chats")
    op.drop_table("chats")
    op.drop_table("settings")
    op.drop_table("accounts")
