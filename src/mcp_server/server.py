"""FastMCP bootstrap — `python -m mcp_server.server` (stdio transport).

Bootstrap sanity (NFR1): every consumer process must resolve the same
DATABASE_URL and pgvector collection; both come from brain_core.config, so
the assert here catches env drift (e.g. a stray override) at startup, not
mid-write. Schema ownership: SQLite (dev/tests) may create_all; a Postgres
schema is owned by Alembic — fail fast when tables are missing instead of
silently create_all-ing around the migration history.
"""

from __future__ import annotations

import sqlalchemy as sa

from brain_core.config import DATABASE_URL, MEMORY_COLLECTION
from brain_core.db import engine, init_db

from .tools import mcp


def bootstrap() -> None:
    assert str(engine.url) == str(sa.make_url(DATABASE_URL)), (
        f"engine url {engine.url!r} != configured DATABASE_URL — single-source violation (NFR1)"
    )
    assert MEMORY_COLLECTION == "brain_memory"
    if DATABASE_URL.startswith("sqlite"):
        init_db()
        return
    if "nodes" not in sa.inspect(engine).get_table_names():
        raise RuntimeError(
            "Postgres schema missing — run `alembic upgrade head` first "
            "(create_all would bypass migration history)"
        )


def main() -> None:
    bootstrap()
    mcp.run()  # stdio — the agent CLI spawns this process


if __name__ == "__main__":
    main()
