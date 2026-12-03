import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"

ATTACHMENT_KIND = (
    "CASE WHEN media_type = 'photo' AND file_name IS NULL AND extension = 'jpg' THEN 1 ELSE 0 END"
)


def upgrade():
    op.create_index(
        "ix_media_account_duration",
        "media",
        ["account_id", "is_deleted", "duration", "id", "chat_id"],
    )
    op.create_index(
        "ix_media_account_date",
        "media",
        ["account_id", "is_deleted", "message_date", "id", "chat_id"],
    )
    op.drop_index("ix_media_account_attachment", table_name="media")
    op.create_index(
        "ix_media_account_attachment",
        "media",
        ["account_id", "is_deleted", "telegram_document_id", sa.text(ATTACHMENT_KIND), "chat_id"],
    )


def downgrade():
    op.drop_index("ix_media_account_duration", table_name="media")
    op.drop_index("ix_media_account_date", table_name="media")
    op.drop_index("ix_media_account_attachment", table_name="media")
    op.create_index(
        "ix_media_account_attachment",
        "media",
        ["account_id", "is_deleted", "telegram_document_id", "chat_id"],
    )
