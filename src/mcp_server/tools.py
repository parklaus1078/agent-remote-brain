"""The MCP tool surface (Phase 1 minimal set, impl plan §3/§6).

Every tool opens its own Session (one unit of work per call) and wraps ONE
brain_core function. Error convention: tools return {"ok": False, "error": …}
for domain failures (unknown ids, bad enums) instead of raising — the agent
can read and correct; only infrastructure failures raise.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

from mcp.server.fastmcp import FastMCP

from brain_core import knowledge, store, workspace
from brain_core.db import SessionLocal
from brain_core.memory import MEMORY
from brain_core.models import Node

mcp = FastMCP("agent-brain")


@contextmanager
def _session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _project_of(db, node_id: str) -> str | None:
    node = db.get(Node, node_id)
    return node.project_id if node else None


@mcp.tool()
def ensure_project(path: str | None = None) -> dict:
    """Resolve (auto-detecting from the working directory's git remote or
    directory name) — and create if missing — the project for a checkout.
    Call once at the start of work in a repo."""
    with _session() as db:
        return workspace.ensure_project(db, path or os.getcwd())


@mcp.tool()
def list_projects() -> list[dict]:
    """One summary row per project — the cross-project portfolio view."""
    with _session() as db:
        return store.list_projects(db)


@mcp.tool()
def create_ticket(project: str, title: str, intent: str = "", branch: str | None = None) -> dict:
    """Create a backlog ticket. `branch` anchors branch=ticket (the hook then
    records that branch's commits onto this ticket automatically)."""
    with _session() as db:
        tid = store.add_ticket(db, project, title, intent=intent, branch=branch)
        if tid is None:
            return {"ok": False, "error": f"unknown project: {project}"}
        return {"ok": True, "id": tid}


@mcp.tool()
def add_task(ticket: str, title: str, intent: str = "", acceptance: list | None = None) -> dict:
    """Break a ticket down: append one backlog task under it."""
    with _session() as db:
        pid = _project_of(db, ticket)
        if pid is None:
            return {"ok": False, "error": f"unknown ticket: {ticket}"}
        tid = store.add_task(db, pid, ticket, title, intent=intent, acceptance=acceptance)
        if tid is None:
            return {"ok": False, "error": f"not a ticket: {ticket}"}
        return {"ok": True, "id": tid}


@mcp.tool()
def set_task_status(task: str, status: str) -> dict:
    """Move a task on the kanban: backlog | in_progress | review | done | blocked.
    (Commits usually do this for you via the record hook — use this for manual
    moves like starting work or requesting review.)"""
    with _session() as db:
        pid = _project_of(db, task)
        if pid is None:
            return {"ok": False, "error": f"unknown task: {task}"}
        out = store.set_task_status(db, pid, task, status)
        return out if out is not None else {"ok": False, "error": f"not a task: {task}"}


@mcp.tool()
def set_active_ticket(ticket: str) -> dict:
    """Pin the active ticket explicitly — overrides branch inference (use when
    working on main/detached HEAD, or juggling several tickets)."""
    with _session() as db:
        pid = _project_of(db, ticket)
        if pid is None:
            return {"ok": False, "error": f"unknown ticket: {ticket}"}
        ok = store.set_active_ticket(db, pid, ticket)
        return {"ok": ok} if ok else {"ok": False, "error": f"not a ticket: {ticket}"}


@mcp.tool()
def remember(
    project: str,
    text: str,
    kind: str = "decision",
    title: str | None = None,
    refs: list[str] | None = None,
) -> dict:
    """Persist a decision/note (full text) and index it for recall — the
    knowledge write path. `refs` links it to the tasks/tickets it belongs to."""
    with _session() as db:
        return knowledge.remember(db, MEMORY, project, text, kind=kind, title=title, refs=refs)


@mcp.tool()
def ingest_document(path: str, project: str = "library", title: str | None = None) -> dict:
    """Ingest external reference material for recall — a file (.md/.txt/.rst/
    .html/.pdf) or a whole directory (e.g. an exported official-docs repo).
    Defaults to the shared `library` project; document hits surface in EVERY
    project's recall. Re-ingesting a changed file refreshes it (no duplicates)."""
    with _session() as db:
        return knowledge.ingest_path(db, MEMORY, path, project_id=project)


@mcp.tool()
def recall(query: str, project: str | None = None, k: int = 5) -> list[dict]:
    """Semantic search over remembered knowledge (optionally project-scoped).
    Check this BEFORE re-deciding something — past decisions live here."""
    with _session() as db:
        return knowledge.recall(db, MEMORY, query, project_id=project, k=k)


@mcp.tool()
def get_graph(project: str) -> dict:
    """The full {nodes, edges} graph for a project — the same source the web
    map/board renders."""
    with _session() as db:
        return store.get_graph(db, project)


@mcp.tool()
def list_tickets(project: str, status: str | None = None) -> list[dict]:
    """Backlog-ordered tickets for a project (optionally filtered by status)."""
    with _session() as db:
        return store.list_tickets(db, project, status=status)


@mcp.tool()
def set_ticket_status(ticket: str, status: str) -> dict:
    """Coarse ticket status override (board display usually derives from its
    tasks): backlog | in_progress | review | done | blocked."""
    with _session() as db:
        pid = _project_of(db, ticket)
        if pid is None:
            return {"ok": False, "error": f"unknown ticket: {ticket}"}
        out = store.set_ticket_status(db, pid, ticket, status)
        return out if out is not None else {"ok": False, "error": f"not a ticket: {ticket}"}


@mcp.tool()
def get_ticket(ticket: str) -> dict:
    """One ticket with its ordered tasks, decisions, and touched files."""
    with _session() as db:
        pid = _project_of(db, ticket)
        if pid is None:
            return {"ok": False, "error": f"unknown ticket: {ticket}"}
        out = store.get_ticket(db, pid, ticket)
        return out if out is not None else {"ok": False, "error": f"not a ticket: {ticket}"}


@mcp.tool()
def reprioritize(ticket: str, before: str | None = None) -> dict:
    """Move a ticket in the backlog — before another ticket, or to the end
    when `before` is omitted."""
    with _session() as db:
        pid = _project_of(db, ticket)
        if pid is None:
            return {"ok": False, "error": f"unknown ticket: {ticket}"}
        out = store.reprioritize(db, pid, ticket, before=before)
        return out if out is not None else {"ok": False, "error": f"not a ticket: {ticket}"}


@mcp.tool()
def block_task(task: str, reason: str, blocked_by: str | None = None) -> dict:
    """Mark a task blocked (with the reason; optional blocking task for a
    `blocks` dependency edge)."""
    with _session() as db:
        pid = _project_of(db, task)
        if pid is None:
            return {"ok": False, "error": f"unknown task: {task}"}
        out = store.block_task(db, pid, task, reason, blocked_by=blocked_by)
        return out if out is not None else {"ok": False, "error": f"not a task: {task}"}


@mcp.tool()
def unblock_task(task: str) -> dict:
    """Unblock a task — restores its pre-block status and drops the blocking edges."""
    with _session() as db:
        pid = _project_of(db, task)
        if pid is None:
            return {"ok": False, "error": f"unknown task: {task}"}
        out = store.unblock_task(db, pid, task)
        return out if out is not None else {"ok": False, "error": f"not a task: {task}"}


@mcp.tool()
def link_code(task: str, path: str) -> dict:
    """Manually link a code file to a task (the hook links commit-touched
    files automatically — this is the correction path)."""
    with _session() as db:
        pid = _project_of(db, task)
        if pid is None:
            return {"ok": False, "error": f"unknown task: {task}"}
        out = store.link_file(db, pid, task, path, as_test=False)
        return out if out is not None else {"ok": False, "error": f"not a task: {task}"}


@mcp.tool()
def link_test(task: str, path: str) -> dict:
    """Manually link a test file to a task (tested_by)."""
    with _session() as db:
        pid = _project_of(db, task)
        if pid is None:
            return {"ok": False, "error": f"unknown task: {task}"}
        out = store.link_file(db, pid, task, path, as_test=True)
        return out if out is not None else {"ok": False, "error": f"not a task: {task}"}
