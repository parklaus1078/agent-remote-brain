"""Add `document` to the node-kind vocabulary — external reference material
(exported official docs, PDF prints) ingested for recall.

Revision ID: 0004
Revises: 0003
"""
from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_OLD = ("project", "ticket", "task", "decision", "note", "code", "test")
_NEW = ("project", "ticket", "task", "decision", "note", "document", "code", "test")


def _chk(values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"kind IN ({quoted})"


def upgrade() -> None:
    op.drop_constraint("nodes_kind_chk", "nodes", type_="check")
    op.create_check_constraint("nodes_kind_chk", "nodes", _chk(_NEW))


def downgrade() -> None:
    op.execute("DELETE FROM nodes WHERE kind = 'document'")  # lossy by design
    op.drop_constraint("nodes_kind_chk", "nodes", type_="check")
    op.create_check_constraint("nodes_kind_chk", "nodes", _chk(_OLD))
