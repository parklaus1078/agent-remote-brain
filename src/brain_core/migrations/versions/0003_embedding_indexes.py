"""Expression indexes on the pgvector collection's metadata (node_id backref,
project scope) — used by the delete-by-node reindex pass and project recall.

Conditional: langchain-postgres creates its own tables lazily on first PGVector
use, so this is a no-op until then (idempotent — safe to re-run after the table
appears via `alembic upgrade head` or the runtime ensure below).

Revision ID: 0003
Revises: 0002
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "langchain_pg_embedding" not in sa.inspect(bind).get_table_names():
        return  # collection not created yet — re-run this revision after first use
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_embedding_node_id "
        "ON langchain_pg_embedding ((cmetadata->>'node_id'))"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_embedding_project "
        "ON langchain_pg_embedding ((cmetadata->>'project_id'))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_embedding_project")
    op.execute("DROP INDEX IF EXISTS ix_embedding_node_id")
