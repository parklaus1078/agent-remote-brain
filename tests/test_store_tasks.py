from brain_core.store import (
    add_task,
    add_ticket,
    create_project,
    resolve_ticket,
    set_active_ticket,
    set_task_status,
)


def _setup(session):
    create_project(session, "p", "P")
    return add_ticket(session, "p", "Feature", branch="feature/x")


def test_add_task_appends_under_ticket(session):
    tid = _setup(session)
    t1 = add_task(session, "p", tid, "first", intent="do", acceptance=[{"text": "ok"}])
    t2 = add_task(session, "p", tid, "second")
    assert (t1, t2) == ("p-1-s1", "p-1-s2")
    assert add_task(session, "p", "nope", "x") is None
    assert add_task(session, "p", "p", "x") is None  # a project node is not a ticket


def test_set_task_status_validates(session):
    tid = _setup(session)
    task = add_task(session, "p", tid, "t")
    assert set_task_status(session, "p", task, "in_progress") == {
        "ok": True, "taskId": task, "status": "in_progress",
    }
    assert set_task_status(session, "p", task, "executing")["ok"] is False  # old vocab
    assert set_task_status(session, "p", "nope", "done") is None


def test_resolve_ticket_precedence(session):
    tid = _setup(session)
    other = add_ticket(session, "p", "Other", branch="feature/y")

    # branch match
    assert resolve_ticket(session, "p", "feature/x").id == tid
    assert resolve_ticket(session, "p", "feature/y").id == other
    # no inference from main/detached
    assert resolve_ticket(session, "p", "main") is None
    assert resolve_ticket(session, "p", None) is None
    # explicit override beats the branch
    assert set_active_ticket(session, "p", other) is True
    assert resolve_ticket(session, "p", "feature/x").id == other
    assert resolve_ticket(session, "p", None).id == other  # override works detached too


def test_set_active_ticket_rejects_foreign(session):
    _setup(session)
    assert set_active_ticket(session, "p", "nope") is False
    assert set_active_ticket(session, "p", "p") is False  # project node, not a ticket
