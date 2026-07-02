"""SQLAlchemy setup — engine, Session factory, and create_all for tests.

Lifted from agent-system-v3 api/app/db.py. Stripped: the LangGraph checkpointer
(executor-only) and the in-process revision counters (they only see their own
process's writes; the multi-process read_api derives its ETag from the DB
instead — max(nodes.updated_at)).
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import DATABASE_URL


class Base(DeclarativeBase):
    pass


def _make_engine(url: str):
    # In-memory SQLite is per-connection; share one connection across threads so
    # every consumer in a test process sees the same database.
    if url.startswith("sqlite") and ":memory:" in url:
        return create_engine(
            url,
            future=True,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    if url.startswith("postgres"):
        # Fail fast on an unreachable DB. psycopg's default is a ~2-minute
        # silent wait — fatal for stdio-spawned consumers (an MCP server that
        # hangs in bootstrap never answers `initialize` and just looks
        # "failed to connect" with zero diagnostics).
        return create_engine(url, future=True, connect_args={"connect_timeout": 5})
    return create_engine(url, future=True)


engine = _make_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


def init_db(eng=engine) -> None:
    """create_all for tests/dev bootstrap. Real Postgres schema is owned by
    Alembic (brain_core/migrations); the ORM CheckConstraints make SQLite
    reproduce the same kind/status contracts (dual-backend parity)."""
    from . import models  # noqa: F401  (register tables on Base.metadata)

    Base.metadata.create_all(eng)


def get_session() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
