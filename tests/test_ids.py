from brain_core.ids import next_task_id, next_ticket_id, slugify, unique_slug
from brain_core.models import Node
from brain_core.store import create_project


def test_slugify_basic_and_length_cap():
    assert slugify("My Cool Project!") == "my-cool-project"
    assert len(slugify("x" * 100)) <= 40


def test_slugify_korean_collapses_to_fallback():
    # Non-ascii collapses away — the fallback keeps the slug non-empty.
    assert slugify("한국어 프로젝트") == "project"
    assert slugify("한국어", fallback="brain") == "brain"


def test_unique_slug_collision(session):
    create_project(session, "demo", "Demo")
    assert unique_slug(session, "demo") == "demo-2"
    assert unique_slug(session, "fresh") == "fresh"
    assert unique_slug(session, "") == "project"


def test_next_ticket_id_fresh_and_increment(session):
    create_project(session, "p", "P")
    assert next_ticket_id(session, "p") == "p-1"
    session.add(Node(id="p-1", project_id="p", kind="ticket", title="t1", status="backlog"))
    session.add(Node(id="p-3", project_id="p", kind="ticket", title="t3", status="backlog"))
    session.commit()
    assert next_ticket_id(session, "p") == "p-4"  # max+1, gaps are not reused


def test_next_ticket_id_counts_legacy_t_prefix(session):
    create_project(session, "p", "P")
    session.add(Node(id="p-t7", project_id="p", kind="ticket", title="legacy", status="backlog"))
    session.commit()
    assert next_ticket_id(session, "p") == "p-8"


def test_next_task_id(session):
    create_project(session, "p", "P", tickets=[{"title": "T"}])
    assert next_task_id(session, "p-1") == "p-1-s1"
    session.add(Node(id="p-1-s1", project_id="p", kind="task", title="s", status="backlog"))
    session.commit()
    assert next_task_id(session, "p-1") == "p-1-s2"
