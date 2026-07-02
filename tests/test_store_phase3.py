from brain_core.models import Edge, Node
from brain_core.store import (
    add_task,
    add_ticket,
    block_task,
    create_project,
    get_ticket,
    link_file,
    list_tickets,
    reprioritize,
    set_task_status,
    set_ticket_status,
    unblock_task,
)


def _three_tickets(session):
    create_project(session, "p", "P")
    return [add_ticket(session, "p", f"T{i}") for i in (1, 2, 3)]


def test_list_tickets_ordered_and_filtered(session):
    t1, t2, t3 = _three_tickets(session)
    set_ticket_status(session, "p", t2, "done")
    rows = list_tickets(session, "p")
    assert [r["id"] for r in rows] == [t1, t2, t3]
    assert [r["id"] for r in list_tickets(session, "p", status="done")] == [t2]


def test_set_ticket_status_validates(session):
    (t1, _, _) = _three_tickets(session)
    assert set_ticket_status(session, "p", t1, "planning")["ok"] is False  # old vocab
    assert set_ticket_status(session, "p", "nope", "done") is None


def test_reprioritize_before_and_to_end(session):
    t1, t2, t3 = _three_tickets(session)
    reprioritize(session, "p", t3, before=t1)  # t3 first
    assert [r["id"] for r in list_tickets(session, "p")] == [t3, t1, t2]
    reprioritize(session, "p", t3)  # back to the end
    assert [r["id"] for r in list_tickets(session, "p")] == [t1, t2, t3]
    assert reprioritize(session, "p", t1, before="nope")["ok"] is False


def test_block_unblock_roundtrip(session):
    (t1, _, _) = _three_tickets(session)
    task = add_task(session, "p", t1, "work")
    blocker = add_task(session, "p", t1, "prereq")
    set_task_status(session, "p", task, "in_progress")

    out = block_task(session, "p", task, "waiting on prereq", blocked_by=blocker)
    assert out["status"] == "blocked"
    node = session.get(Node, task)
    assert node.data["reason"] == "waiting on prereq"
    assert session.get(Edge, f"blocks:{blocker}:{task}") is not None

    out = unblock_task(session, "p", task)
    assert out["status"] == "in_progress"  # restored, not reset
    node = session.get(Node, task)
    assert "reason" not in node.data
    assert session.get(Edge, f"blocks:{blocker}:{task}") is None


def test_link_file_merges_with_ingest_ids(session):
    (t1, _, _) = _three_tickets(session)
    task = add_task(session, "p", t1, "work")
    code = link_file(session, "p", task, "src/x.py")
    test = link_file(session, "p", task, "tests/test_x.py", as_test=True)
    assert code["nodeId"] == "cr:src/x.py" and test["edgeId"].startswith("tested_by:")
    # idempotent (same synthetic ids as diff ingest)
    again = link_file(session, "p", task, "src/x.py")
    assert again == code
    assert session.query(Node).filter(Node.kind == "code").count() == 1


def test_get_ticket_aggregates(session):
    (t1, _, _) = _three_tickets(session)
    task = add_task(session, "p", t1, "work")
    link_file(session, "p", task, "src/x.py")
    out = get_ticket(session, "p", t1)
    assert out["id"] == t1
    assert [t["id"] for t in out["tasks"]] == [task]
    assert out["files"] == ["src/x.py"]
    assert get_ticket(session, "p", "nope") is None
