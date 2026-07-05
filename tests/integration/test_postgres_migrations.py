"""Postgres-only integration — the Phase 0 success criteria that SQLite cannot
attest (impl plan §6): the v3→brain migration with real legacy rows, unbounded
ids under real VARCHAR enforcement (NFR4), the updated_at trigger, DDL
roundtrip, and an empty autogenerate diff.

Opt-in: set BRAIN_TEST_PG_URL to a DISPOSABLE database, e.g.
  BRAIN_TEST_PG_URL=postgresql+psycopg://ct:ct@localhost:5432/brain_test
Every test recreates the schema from scratch (drop_all of anything present).
"""

from __future__ import annotations

import os
import time

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext

PG_URL = os.getenv("BRAIN_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="BRAIN_TEST_PG_URL not set")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _alembic_cfg() -> Config:
    cfg = Config(os.path.join(REPO_ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(REPO_ROOT, "src/brain_core/migrations"))
    cfg.set_main_option("sqlalchemy.url", PG_URL)
    return cfg


@pytest.fixture()
def pg_engine():
    engine = sa.create_engine(PG_URL, future=True)
    with engine.begin() as c:  # wipe everything, including alembic_version
        c.execute(sa.text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
        c.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    yield engine
    engine.dispose()


LEGACY_NODES = [
    # every remap target: kinds objective/step/code_region, statuses planning/
    # executing/awaiting_review, a long >64-char id, data.order, legacy -t{n}
    ("proj", "proj", "objective", "Old Project", None, "{}"),
    ("proj-1", "proj", "ticket", "Ticket one", "planning", '{"order": 3}'),
    ("proj-t2", "proj", "ticket", "Legacy ticket", "executing", "{}"),
    ("proj-1-s1", "proj", "step", "Step one", "awaiting_review", "{}"),
    ("cr:" + "deep/path/" * 8 + "impl.py", "proj", "code_region", "impl", None, "{}"),
    ("dec-1", "proj", "decision", "We chose X because Y.", None, "{}"),
]


def _seed_legacy(engine) -> None:
    with engine.begin() as c:
        for id_, pid, kind, label, status, data in LEGACY_NODES:
            c.execute(
                sa.text(
                    "INSERT INTO nodes (id, project_id, kind, label, status, data) "
                    "VALUES (:id, :pid, :kind, :label, :status, CAST(:data AS json))"
                ),
                {"id": id_, "pid": pid, "kind": kind, "label": label,
                 "status": status, "data": data},
            )
        c.execute(
            sa.text(
                "INSERT INTO edges (id, project_id, src, dst, kind) VALUES "
                "('has-proj-1', 'proj', 'proj', 'proj-1', 'has'), "
                "('prod-1', 'proj', 'proj-1-s1', 'dec-1', 'produced')"
            )
        )
        c.execute(
            sa.text(
                "INSERT INTO messages (project_id, type, author, text, refs, ts) VALUES "
                "('proj', 'decision', 'agent', 'hello', CAST('[]' AS json), '2026-01-01')"
            )
        )


def test_legacy_migration_remaps_everything(pg_engine):
    cfg = _alembic_cfg()
    command.upgrade(cfg, "0001")
    _seed_legacy(pg_engine)
    command.upgrade(cfg, "head")

    with pg_engine.connect() as c:
        kinds = set(c.execute(sa.text("SELECT DISTINCT kind FROM nodes")).scalars())
        assert kinds <= {"project", "ticket", "task", "decision", "note", "code", "test"}
        statuses = set(
            c.execute(sa.text("SELECT DISTINCT status FROM nodes WHERE status IS NOT NULL")).scalars()
        )
        assert statuses <= {"backlog", "in_progress", "review", "done", "blocked"}

        # ids are NEVER rewritten
        ids = set(c.execute(sa.text("SELECT id FROM nodes")).scalars())
        assert ids == {n[0] for n in LEGACY_NODES}

        # ordering backfill: data.order wins; legacy -t{n} suffix read too
        rows = dict(c.execute(sa.text("SELECT id, ordering FROM nodes WHERE kind='ticket'")).all())
        assert rows["proj-1"] == 3.0 and rows["proj-t2"] == 2.0

        # decision text moved label→content
        content = c.execute(sa.text("SELECT content FROM nodes WHERE id='dec-1'")).scalar()
        assert content == "We chose X because Y."

        # produced edges retired; no orphan edges
        assert c.execute(sa.text("SELECT count(*) FROM edges WHERE kind='produced'")).scalar() == 0
        orphans = c.execute(
            sa.text(
                "SELECT count(*) FROM edges e WHERE NOT EXISTS "
                "(SELECT 1 FROM nodes n WHERE n.id = e.src) OR NOT EXISTS "
                "(SELECT 1 FROM nodes n WHERE n.id = e.dst)"
            )
        ).scalar()
        assert orphans == 0

        # messages table dropped
        assert "messages" not in sa.inspect(pg_engine).get_table_names()


def test_check_constraints_enforced_on_postgres(pg_engine):
    command.upgrade(_alembic_cfg(), "head")
    with pg_engine.connect() as c:
        with pytest.raises(sa.exc.IntegrityError):
            c.execute(
                sa.text("INSERT INTO nodes (id, project_id, kind) VALUES ('x', 'p', 'bogus')")
            )
        c.rollback()
        with pytest.raises(sa.exc.IntegrityError):
            c.execute(
                sa.text(
                    "INSERT INTO nodes (id, project_id, kind, status) "
                    "VALUES ('x', 'p', 'task', 'executing')"
                )
            )


def test_document_kind_accepted_after_0004(pg_engine):
    command.upgrade(_alembic_cfg(), "head")
    with pg_engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO nodes (id, project_id, kind, title, content) "
                "VALUES ('doc:/x/guide.md', 'library', 'document', 'guide', 'ref text')"
            )
        )


def test_long_ids_accepted_on_postgres(pg_engine):
    """NFR4 where it matters: Postgres enforces VARCHAR caps; SQLite doesn't."""
    command.upgrade(_alembic_cfg(), "head")
    long_id = "cr:" + "very/deep/path/" * 6 + "file.py"
    edge_id = f"touch:proj-1-s1:{long_id[3:]}"
    assert len(long_id) > 64 and len(edge_id) > 64
    with pg_engine.begin() as c:
        c.execute(
            sa.text("INSERT INTO nodes (id, project_id, kind, title) VALUES (:i, 'p', 'code', 'f')"),
            {"i": long_id},
        )
        c.execute(
            sa.text(
                "INSERT INTO edges (id, project_id, src, dst, kind) "
                "VALUES (:e, 'p', 'src-node', :d, 'touches')"
            ),
            {"e": edge_id, "d": long_id},
        )


def test_updated_at_trigger_fires_for_raw_sql(pg_engine):
    """The trigger must cover writers outside the ORM (mcp/cli processes)."""
    command.upgrade(_alembic_cfg(), "head")
    with pg_engine.begin() as c:
        c.execute(sa.text("INSERT INTO nodes (id, project_id, kind, title) VALUES ('n', 'p', 'note', 'a')"))
    with pg_engine.connect() as c:
        created, updated = c.execute(
            sa.text("SELECT created_at, updated_at FROM nodes WHERE id='n'")
        ).one()
    time.sleep(0.02)
    with pg_engine.begin() as c:
        c.execute(sa.text("UPDATE nodes SET title='b' WHERE id='n'"))
    with pg_engine.connect() as c:
        created2, updated2 = c.execute(
            sa.text("SELECT created_at, updated_at FROM nodes WHERE id='n'")
        ).one()
    assert created2 == created  # created_at immutable
    assert updated2 > updated  # trigger advanced updated_at


def test_ddl_roundtrip_and_autogenerate_empty(pg_engine):
    """upgrade head → downgrade base → upgrade head, then Base.metadata vs the
    migrated schema must show NO diff (Postgres-only artifacts excluded)."""
    cfg = _alembic_cfg()
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")

    from brain_core.db import Base
    from brain_core.migrations.filters import include_object

    with pg_engine.connect() as conn:
        ctx = MigrationContext.configure(
            conn, opts={"compare_type": True, "include_object": include_object},
        )
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"schema drift: {diff}"
