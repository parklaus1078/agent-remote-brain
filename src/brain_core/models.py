"""Graph schema — nodes/edges (single adjacency-list graph) + global settings.

Evolved from agent-system-v3 (impl plan §1):
- vocabulary: objective→project, step→task, code_region→code (+ new `note`);
  edge `produced` dropped, `blocks` added.
- `label` → `title` (short, indexable) + new `content` (unbounded long-form
  original text — the embedding source; TOAST handles size on Postgres).
- new first-class `ordering` (kanban/backlog position — reorder = one value),
  `created_at`/`updated_at` (audit + the read_api ETag source).
- every id/ref/enum/label column is UNBOUNDED text (NFR4). v3 lesson: Postgres
  enforces VARCHAR length and rejected 64+ char `cr:{path}` ids while SQLite
  silently ignored it — so a too-small cap passed every test but broke prod.
- kind/status CHECKs live HERE (__table_args__), not only in Alembic, so the
  SQLite create_all used by unit tests reproduces the same contract Postgres
  enforces (dual-backend parity; v3 lesson again).
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, CheckConstraint, DateTime, Float, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

NODE_KINDS = ("project", "ticket", "task", "decision", "note", "document", "code", "test")
TASK_STATUSES = ("backlog", "in_progress", "review", "done", "blocked")
EDGE_KINDS = ("has", "subdivides", "touches", "tested_by", "decided", "blocks")

# jsonb on Postgres (GIN-indexable), plain JSON elsewhere (SQLite tests).
JsonDict = JSON().with_variant(JSONB(), "postgresql")


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


class Node(Base):
    __tablename__ = "nodes"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_quoted(NODE_KINDS)})", name="nodes_kind_chk"),
        CheckConstraint(
            f"status IS NULL OR status IN ({_quoted(TASK_STATUSES)})",
            name="nodes_status_chk",
        ),
        Index("ix_nodes_project_kind_status", "project_id", "kind", "status"),
        Index("ix_nodes_project_ordering", "project_id", "ordering"),
        # data-GIN / content-FTS indexes are Postgres-only → Alembic 0002.
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    title: Mapped[str | None] = mapped_column(String, default=None)
    status: Mapped[str | None] = mapped_column(String, default=None)
    ordering: Mapped[float | None] = mapped_column(Float, default=None)
    content: Mapped[str | None] = mapped_column(String, default=None)
    data: Mapped[dict] = mapped_column(JsonDict, default=dict, server_default=text("'{}'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # ORM onupdate covers same-process writes; the Postgres trigger (Alembic
    # 0002) covers raw-SQL/other-process writers and overrides with server
    # now(). Python-side (not func.now()) because SQLite's CURRENT_TIMESTAMP
    # is SECOND-precision — a same-second update would leave updated_at (and
    # the read_api ETag derived from it) unchanged.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class Edge(Base):
    __tablename__ = "edges"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_quoted(EDGE_KINDS)})", name="edges_kind_chk"),
    )

    # Composite ids like `tested_by:{task_id}:{path}` easily pass 64 chars;
    # src/dst hold (possibly long) node ids. All unbounded — see Node.
    id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(String, index=True)
    src: Mapped[str] = mapped_column(String, index=True)
    dst: Mapped[str] = mapped_column(String, index=True)
    kind: Mapped[str] = mapped_column(String)


class Setting(Base):
    """Global (non-project) key→JSON config — e.g. the coding/planning rules
    defaults. Project-scoped overrides live on the project node's `data`."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JsonDict, default=dict)
