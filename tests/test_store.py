from brain_core.models import Node
from brain_core.store import (
    add_ticket,
    create_project,
    delete_project,
    get_graph,
    list_projects,
    neighbors,
    owning_path,
    save_layout,
    seed_graph,
    set_project_meta,
    task_detail,
    ticket_order,
)


def _demo(session):
    create_project(
        session, "demo", "Demo", tickets=[{"title": "First", "intent": "do it"}],
        description="a demo",
    )


def test_create_project_roundtrip(session):
    _demo(session)
    g = get_graph(session, "demo")
    kinds = {n["id"]: n["kind"] for n in g["nodes"]}
    assert kinds == {"demo": "project", "demo-1": "ticket"}
    (edge,) = g["edges"]
    assert (edge["from"], edge["to"], edge["kind"]) == ("demo", "demo-1", "has")
    ticket = next(n for n in g["nodes"] if n["id"] == "demo-1")
    assert ticket["status"] == "backlog" and ticket["ordering"] == 1.0


def test_create_project_idempotent(session):
    _demo(session)
    again = create_project(session, "demo", "Renamed", tickets=[{"title": "X"}])
    assert again == {"projectId": "demo", "title": "Demo", "tickets": 1, "created": False}


def test_add_ticket_appends_ordering_and_branch(session):
    _demo(session)
    tid = add_ticket(session, "demo", "Second", intent="more", branch="feature/second")
    assert tid == "demo-2"
    t = session.get(Node, tid)
    assert t.ordering == 2.0 and t.data["branch"] == "feature/second"
    assert add_ticket(session, "nope", "X") is None


def test_ticket_order_column_wins_over_id_suffix(session):
    _demo(session)
    t = session.get(Node, "demo-1")
    t.ordering = 9.5
    session.commit()
    assert ticket_order(t) == 9.5
    t.ordering = None
    session.commit()
    assert ticket_order(t) == 1.0  # legacy id-suffix fallback


def test_delete_project_counts_and_missing(session):
    _demo(session)
    out = delete_project(session, "demo")
    assert out == {"ticketIds": ["demo-1"], "nodes": 2, "edges": 1}
    assert get_graph(session, "demo") == {"nodes": [], "edges": []}
    assert delete_project(session, "demo") is None


def test_list_projects_summary(session):
    _demo(session)
    seed_graph(
        session, "demo",
        nodes=[{"id": "demo-1-s1", "kind": "task", "title": "step", "status": "review"}],
        edges=[{"id": "has-s1", "from": "demo-1", "to": "demo-1-s1", "kind": "has"}],
    )
    (row,) = list_projects(session)
    assert row == {
        "projectId": "demo", "title": "Demo", "description": "a demo",
        "tickets": 1, "tasks": 1, "review": 1,
    }


def test_set_project_meta(session):
    _demo(session)
    out = set_project_meta(session, "demo", title="Better", description="")
    assert out == {"projectId": "demo", "title": "Better", "description": None}
    assert set_project_meta(session, "nope", title="X") is None


def test_save_layout_ignores_foreign_and_malformed(session):
    _demo(session)
    create_project(session, "other", "Other")
    n = save_layout(session, "demo", {
        "demo-1": {"x": 10, "y": 20},
        "other": {"x": 1, "y": 2},      # foreign project — ignored
        "demo": {"x": "bad"},            # malformed — ignored
    })
    assert n == 1
    assert session.get(Node, "demo-1").data["pos"] == {"x": 10.0, "y": 20.0}


def test_get_graph_excludes_content(session):
    _demo(session)
    seed_graph(
        session, "demo",
        nodes=[{"id": "d1", "kind": "decision", "title": "short", "content": "long " * 100}],
        edges=[],
    )
    node = next(n for n in get_graph(session, "demo")["nodes"] if n["id"] == "d1")
    assert "content" not in node and node["title"] == "short"


def test_neighbors_directions(session):
    _demo(session)
    assert [n.id for n in neighbors(session, "demo", "demo", "out")] == ["demo-1"]
    assert [n.id for n in neighbors(session, "demo", "demo-1", "in")] == ["demo"]
    assert {n.id for n in neighbors(session, "demo", "demo-1", "both")} == {"demo"}


def test_task_detail_fallback_stored_diff_and_decision(session):
    _demo(session)
    seed_graph(
        session, "demo",
        nodes=[
            {"id": "demo-1-s1", "kind": "task", "title": "impl", "status": "done",
             "data": {"acceptance": [{"text": "passes", "met": True}]}},
            {"id": "cr:src/x.py", "kind": "code", "title": "src/x.py"},
            {"id": "dec1", "kind": "decision", "title": "short", "content": "full decision text"},
        ],
        edges=[
            {"id": "has-s1", "from": "demo-1", "to": "demo-1-s1", "kind": "has"},
            {"id": "touch:demo-1-s1:src/x.py", "from": "demo-1-s1", "to": "cr:src/x.py", "kind": "touches"},
            {"id": "decided:demo-1-s1", "from": "demo-1-s1", "to": "dec1", "kind": "decided"},
        ],
    )
    d = task_detail(session, "demo", "demo-1-s1")
    assert d["node"]["id"] == "demo-1-s1"
    assert d["diff"] == [{"path": "src/x.py", "patch": ""}]  # touched-path fallback
    assert d["decision"] == "full decision text"  # content preferred over title
    assert d["acceptance"] == [{"text": "passes", "met": True}]
    assert d["createdNodeIds"] == ["cr:src/x.py"]

    # stored per-file patches win over the fallback
    t = session.get(Node, "demo-1-s1")
    t.data = {**t.data, "diff": [{"path": "src/x.py", "patch": "@@ -1 +1 @@"}]}
    session.commit()
    assert task_detail(session, "demo", "demo-1-s1")["diff"][0]["patch"] == "@@ -1 +1 @@"


def test_task_detail_missing_is_empty_not_error(session):
    d = task_detail(session, "demo", "gone")
    assert d["node"] is None and d["diff"] == [] and d["createdNodeIds"] == []


def test_owning_path_chain(session):
    _demo(session)
    seed_graph(
        session, "demo",
        nodes=[
            {"id": "demo-1-s1", "kind": "task", "title": "t", "status": "done"},
            {"id": "cr:a.py", "kind": "code", "title": "a.py"},
        ],
        edges=[
            {"id": "e1", "from": "demo-1", "to": "demo-1-s1", "kind": "has"},
            {"id": "e2", "from": "demo-1-s1", "to": "cr:a.py", "kind": "touches"},
        ],
    )
    assert owning_path(session, "demo", "cr:a.py") == ["cr:a.py", "demo-1-s1", "demo-1", "demo"]
