"""Alembic environment — targets brain_core's metadata, url from DATABASE_URL.

Migrations are POSTGRES-ONLY (ALTER TYPE / jsonb / trigger). SQLite unit tests
use Base.metadata.create_all instead — the ORM CheckConstraints reproduce the
same contracts there (dual-backend parity).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine

# repo-root/src on the path even without an editable install
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from brain_core import models  # noqa: F401  (register tables on Base.metadata)
from brain_core.db import Base
from brain_core.migrations.filters import include_object

config = context.config


def _url() -> str:
    override = config.get_main_option("sqlalchemy.url")
    if override:
        return override
    from brain_core.config import DATABASE_URL

    return os.getenv("DATABASE_URL", DATABASE_URL)


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=Base.metadata,
        literal_binds=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), future=True)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
