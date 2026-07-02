"""Test fixtures — hermetic unit env (in-memory SQLite, deterministic embeddings).

Env is FORCED (not setdefault) before brain_core import so a developer's .env
(e.g. a Postgres DATABASE_URL or huggingface embeddings) can never leak into
unit tests — the v3 lesson where an uncommented .env line broke 32 tests.
Postgres integration tests opt in explicitly via BRAIN_TEST_PG_URL.
"""

from __future__ import annotations

import os

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"
os.environ["BRAIN_EMBEDDINGS"] = ""

import pytest  # noqa: E402

from brain_core.db import Base, SessionLocal, engine, init_db  # noqa: E402


@pytest.fixture()
def session():
    """A fresh schema per test on the shared in-memory engine."""
    Base.metadata.drop_all(engine)
    init_db(engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
