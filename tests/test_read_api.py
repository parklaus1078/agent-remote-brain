"""read_api — GET-only surface, DB-derived ETag (FR8)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from brain_core.store import add_ticket, create_project, set_ticket_status
from read_api.main import app

client = TestClient(app)


def test_projects_and_graph_roundtrip(session):
    create_project(session, "p", "P", tickets=[{"title": "T"}])
    assert client.get("/projects").json()[0]["projectId"] == "p"
    g = client.get("/project/p/graph").json()
    assert {n["kind"] for n in g["nodes"]} == {"project", "ticket"}


def test_etag_304_until_any_writer_changes_data(session):
    create_project(session, "p", "P", tickets=[{"title": "T"}])
    first = client.get("/project/p/graph")
    etag = first.headers["etag"]

    # idle poll -> 304
    again = client.get("/project/p/graph", headers={"If-None-Match": etag})
    assert again.status_code == 304

    # a write from OUTSIDE the api process (here: direct store call — same as
    # an MCP tool or the brain CLI) must invalidate the ETag
    set_ticket_status(session, "p", "p-1", "done")
    after = client.get("/project/p/graph", headers={"If-None-Match": etag})
    assert after.status_code == 200
    assert after.headers["etag"] != etag


def test_task_detail_missing_is_empty(session):
    create_project(session, "p", "P")
    body = client.get("/project/p/task/gone").json()
    assert body["node"] is None and body["diff"] == []


def test_no_write_methods_exposed(session):
    create_project(session, "p", "P")
    assert client.post("/project/p/graph").status_code == 405
    routes = {r.path: r.methods for r in app.routes if hasattr(r, "methods")}
    for path, methods in routes.items():
        if path.startswith("/project") or path == "/projects":
            assert methods <= {"GET", "HEAD"}, path
