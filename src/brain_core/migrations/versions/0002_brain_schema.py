"""v3 → brain schema (impl plan §1): vocabulary remap, label→title + content,
first-class ordering/timestamps, unbounded text everywhere (NFR4), CHECKs,
updated_at trigger, messages DROP.

INVARIANT: node ids are NEVER rewritten (edges.src/dst reference them).
Only kind/status/ordering/content change in place.
Postgres-only (ALTER TYPE / jsonb / regexp / plpgsql).

Revision ID: 0002
Revises: 0001
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

NODE_KINDS = ("project", "ticket", "task", "decision", "note", "code", "test")
TASK_STATUSES = ("backlog", "in_progress", "review", "done", "blocked")
EDGE_KINDS = ("has", "subdivides", "touches", "tested_by", "decided", "blocks")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    # ── messages: channel is replaced by the CLI conversation ──────────────
    op.drop_table("messages")

    # ── nodes: rename + unbounded types + new columns ───────────────────────
    op.alter_column("nodes", "label", new_column_name="title")
    op.alter_column("nodes", "project_id", type_=sa.String())
    op.alter_column("nodes", "kind", type_=sa.String())
    op.alter_column("nodes", "title", type_=sa.String(), nullable=True)
    op.alter_column("nodes", "status", type_=sa.String())
    op.add_column("nodes", sa.Column("ordering", sa.Float(), nullable=True))
    op.add_column("nodes", sa.Column("content", sa.String(), nullable=True))
    op.add_column(
        "nodes",
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )
    op.add_column(
        "nodes",
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )
    # v3's ORM made data NOT NULL, but guard hand-altered DBs before jsonb cast.
    op.execute("UPDATE nodes SET data = '{}' WHERE data IS NULL")
    op.alter_column(
        "nodes", "data",
        type_=sa.dialects.postgresql.JSONB(),
        postgresql_using="data::jsonb",
        server_default=sa.text("'{}'"),
        nullable=False,
    )

    # ── vocabulary remap (ids untouched) ────────────────────────────────────
    op.execute("UPDATE nodes SET kind = 'project' WHERE kind = 'objective'")
    op.execute("UPDATE nodes SET kind = 'task'    WHERE kind = 'step'")
    op.execute("UPDATE nodes SET kind = 'code'    WHERE kind = 'code_region'")
    op.execute("UPDATE nodes SET status = 'backlog'     WHERE status = 'planning'")
    op.execute("UPDATE nodes SET status = 'in_progress' WHERE status = 'executing'")
    op.execute("UPDATE nodes SET status = 'review'      WHERE status = 'awaiting_review'")
    # `blocked` existed in v3 with the same name; `done` unchanged.

    # ── ordering backfill: explicit data.order wins, else the -{n} id suffix.
    # Legacy `-t{n}` ids are read too; new colon-style ids have no such suffix,
    # so they simply stay NULL (no clash — see impl plan appendix).
    op.execute(
        """
        UPDATE nodes
        SET ordering = COALESCE(
            (data->>'order')::double precision,
            NULLIF(substring(id from '-t?(\\d+)$'), '')::double precision
        )
        WHERE kind = 'ticket' AND ordering IS NULL
        """
    )

    # ── knowledge nodes: v3 stored the decision TEXT in label — move to content
    op.execute("UPDATE nodes SET content = title WHERE kind = 'decision' AND content IS NULL")

    # ── contracts (added AFTER remap so legacy values can't violate them) ───
    op.create_check_constraint("nodes_kind_chk", "nodes", f"kind IN ({_in(NODE_KINDS)})")
    op.create_check_constraint(
        "nodes_status_chk", "nodes",
        f"status IS NULL OR status IN ({_in(TASK_STATUSES)})",
    )

    # ── updated_at trigger: covers writers outside this ORM process ─────────
    op.execute(
        """
        CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS trigger AS $$
        BEGIN NEW.updated_at := now(); RETURN NEW; END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_nodes_updated_at BEFORE UPDATE ON nodes
        FOR EACH ROW EXECUTE FUNCTION touch_updated_at()
        """
    )

    # ── indexes: composite/query-shaped replace the bare project_id one ─────
    op.drop_index("ix_nodes_project_id", table_name="nodes")
    op.create_index("ix_nodes_project_kind_status", "nodes", ["project_id", "kind", "status"])
    op.create_index("ix_nodes_project_ordering", "nodes", ["project_id", "ordering"])
    op.execute("CREATE INDEX ix_nodes_data_gin ON nodes USING gin (data)")
    op.execute(
        "CREATE INDEX ix_nodes_content_fts ON nodes "
        "USING gin (to_tsvector('simple', coalesce(content, '')))"
    )

    # ── edges: unbounded types, `produced` retired, `blocks` allowed ────────
    op.alter_column("edges", "project_id", type_=sa.String())
    op.alter_column("edges", "kind", type_=sa.String())
    op.execute("DELETE FROM edges WHERE kind = 'produced'")
    op.create_check_constraint("edges_kind_chk", "edges", f"kind IN ({_in(EDGE_KINDS)})")

    # ── settings: unbounded key, jsonb value ────────────────────────────────
    op.alter_column("settings", "key", type_=sa.String())
    op.alter_column(
        "settings", "value",
        type_=sa.dialects.postgresql.JSONB(),
        postgresql_using="value::jsonb",
        nullable=False,
    )


def downgrade() -> None:
    """DDL-shape reverse only (data reverse-remap is lossy by design; a data
    rollback is a pg_dump restore)."""
    op.alter_column("settings", "value", type_=sa.JSON(), postgresql_using="value::json")
    op.alter_column("settings", "key", type_=sa.String(64))

    op.drop_constraint("edges_kind_chk", "edges", type_="check")
    op.alter_column("edges", "kind", type_=sa.String(20))
    op.alter_column("edges", "project_id", type_=sa.String(64))

    op.execute("DROP INDEX IF EXISTS ix_nodes_content_fts")
    op.execute("DROP INDEX IF EXISTS ix_nodes_data_gin")
    op.drop_index("ix_nodes_project_ordering", table_name="nodes")
    op.drop_index("ix_nodes_project_kind_status", table_name="nodes")
    op.create_index("ix_nodes_project_id", "nodes", ["project_id"])

    op.execute("DROP TRIGGER IF EXISTS trg_nodes_updated_at ON nodes")
    op.execute("DROP FUNCTION IF EXISTS touch_updated_at()")

    op.drop_constraint("nodes_status_chk", "nodes", type_="check")
    op.drop_constraint("nodes_kind_chk", "nodes", type_="check")

    op.alter_column("nodes", "data", type_=sa.JSON(), postgresql_using="data::json",
                    server_default=None)
    op.drop_column("nodes", "updated_at")
    op.drop_column("nodes", "created_at")
    op.drop_column("nodes", "content")
    op.drop_column("nodes", "ordering")
    op.alter_column("nodes", "status", type_=sa.String(20))
    op.alter_column("nodes", "title", type_=sa.String(500), nullable=False)
    op.alter_column("nodes", "kind", type_=sa.String(20))
    op.alter_column("nodes", "project_id", type_=sa.String(64))
    op.alter_column("nodes", "title", new_column_name="label")

    op.create_table(
        "messages",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(64), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("author", sa.String(10), nullable=False),
        sa.Column("text", sa.String(2000), nullable=False),
        sa.Column("refs", sa.JSON(), nullable=False),
        sa.Column("ts", sa.String(40), nullable=False),
    )
    op.create_index("ix_messages_project_id", "messages", ["project_id"])
