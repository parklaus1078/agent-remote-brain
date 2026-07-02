"""Cross-process revision: a project's ETag derived from the DB itself."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from brain_core.models import Node


def project_etag(db: Session, project_id: str) -> str:
    """`"{max(updated_at)}:{count}"` — advances on any insert/update by any
    writer process (the trigger keeps updated_at honest for raw SQL too);
    the count term catches pure deletes."""
    stamp, count = db.execute(
        select(func.max(Node.updated_at), func.count(Node.id)).where(
            Node.project_id == project_id
        )
    ).one()
    # isoformat (T separator): RFC 7232 etagc forbids spaces — a spaced value
    # risks proxy mangling (str(datetime) renders "YYYY-MM-DD HH:…").
    if stamp is None:
        return 'W/"empty:0"'
    text = stamp.isoformat() if hasattr(stamp, "isoformat") else str(stamp).replace(" ", "T")
    return f'W/"{text}:{count}"'
