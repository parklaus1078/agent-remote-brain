"""CHECK contracts must hold on SQLite too (ORM __table_args__), so unit tests
can't go green on values Postgres would reject — the v3 dual-backend lesson."""

import pytest
from sqlalchemy.exc import IntegrityError

from brain_core.models import Edge, Node, TASK_STATUSES


def test_bogus_node_kind_rejected(session):
    session.add(Node(id="x", project_id="p", kind="bogus", title="x"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_bogus_status_rejected(session):
    session.add(Node(id="x", project_id="p", kind="task", title="x", status="executing"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_retired_edge_kind_produced_rejected(session):
    session.add(Edge(id="e", project_id="p", src="a", dst="b", kind="produced"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


@pytest.mark.parametrize("status", TASK_STATUSES)
def test_every_lifecycle_status_accepted(session, status):
    session.add(Node(id=f"t-{status}", project_id="p", kind="task", title="t", status=status))
    session.commit()


def test_null_status_accepted(session):
    session.add(Node(id="proj", project_id="p", kind="project", title="P"))
    session.commit()


def test_unbounded_long_id_accepted(session):
    # >64 chars — the v3 VARCHAR(64) overflow class (NFR4). SQLite never enforced
    # length; the Postgres integration test re-asserts this where it matters.
    long_id = "cr:" + "very/deep/nested/path/" * 5 + "file.py"
    assert len(long_id) > 64
    session.add(Node(id=long_id, project_id="p", kind="code", title="f"))
    session.commit()
    assert session.get(Node, long_id) is not None
