import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"

CHAT_FIELDS = (
    "account_id",
    "available",
    "protected",
    "title",
    "username",
    "telegram_chat_id",
    "chat_type",
)
TABLE_KINDS = {
    "media": "media",
    "chats": "media",
    "local_analysis": "text",
    "preview_analysis": "preview",
}


def owner(table: str, row: str) -> str:
    if table in {"media", "chats"}:
        return f"{row}.account_id"
    return f"(SELECT account_id FROM media WHERE id = {row}.media_id)"


def upgrade():
    op.create_table(
        "catalog_revisions",
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("accounts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("kind", sa.String(), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
    )
    for table, kind in TABLE_KINDS.items():
        # Chat counters and queue state are written often and do not affect the catalog.
        operations = ("update",) if table == "chats" else ("insert", "update", "delete")
        for operation in operations:
            if operation == "update":
                owners = (
                    f"SELECT {owner(table, 'OLD')} AS account_id UNION SELECT {owner(table, 'NEW')}"
                )
            else:
                row = "NEW" if operation == "insert" else "OLD"
                owners = f"SELECT {owner(table, row)} AS account_id"
            event = operation.upper()
            condition = ""
            if table == "chats":
                event += " OF " + ", ".join(CHAT_FIELDS)
                condition = " WHEN " + " OR ".join(
                    f"old.{field} IS NOT new.{field}" for field in CHAT_FIELDS
                )
            op.execute(
                f"CREATE TRIGGER catalog_revision_{table}_{operation} AFTER {event} ON {table}{condition} "
                f"BEGIN INSERT INTO catalog_revisions (account_id, kind, revision) "
                f"SELECT account_id, '{kind}', 1 FROM ({owners}) WHERE account_id IS NOT NULL "
                "ON CONFLICT (account_id, kind) DO UPDATE SET revision = revision + 1; END"
            )


def downgrade():
    for table in TABLE_KINDS:
        for operation in ("insert", "update", "delete"):
            op.execute(f"DROP TRIGGER IF EXISTS catalog_revision_{table}_{operation}")
    op.drop_table("catalog_revisions")
