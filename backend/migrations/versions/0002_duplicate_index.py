from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.create_index(
        "ix_media_account_attachment",
        "media",
        ["account_id", "is_deleted", "telegram_document_id", "chat_id"],
    )


def downgrade():
    op.drop_index("ix_media_account_attachment", table_name="media")
