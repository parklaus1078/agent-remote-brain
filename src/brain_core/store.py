"""Graph CRUD — projects/tickets/tasks as nodes + edges, pure Session-taking functions.

Lifted from agent-system-v3 graph/store.py with the new vocabulary
(project|ticket|task|decision|note|code|test; backlog|in_progress|review|done|blocked).
Stripped: reconcile_stale_execution / next_ticket / review_step / approve_plan —
the executor/lifecycle state machine is gone (the agent CLI owns execution).

Serialization note: get_graph deliberately excludes `content` (long-form text) —
the map/board view doesn't need it; task_detail / recall carry it.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .ids import next_task_id, next_ticket_id
from .models import TASK_STATUSES, Edge, Node


def ticket_order(t: Node) -> float:
    """A ticket's backlog position (smaller = earlier). The first-class
    `ordering` column wins; else the creation index from the `-{n}` id suffix
    (legacy rows), so unset tickets keep their natural order."""
    if t.ordering is not None:
        return float(t.ordering)
    from .ids import _TICKET_NUM_RE  # id-suffix fallback shares the id grammar

    m = _TICKET_NUM_RE.search(t.id)
    return float(m.group(1)) if m else 0.0


def _project_node(db: Session, project_id: str) -> Node | None:
    return db.scalars(
        select(Node).where(Node.project_id == project_id, Node.kind == "project")
    ).first()


def create_project(
    db: Session,
    slug: str,
    title: str,
    tickets: list[dict] | None = None,
    description: str | None = None,
) -> dict:
    """Create a project node (id=slug) + its tickets (status=backlog) + `has`
    edges, in one transaction. Idempotent: if `slug` is already a project this
    is a no-op merge (created=False) so a re-submit can't duplicate."""
    existing = db.get(Node, slug)
    if existing is not None and existing.kind == "project":
        n = len(
            db.scalars(
                select(Node).where(Node.project_id == slug, Node.kind == "ticket")
            ).all()
        )
        return {"projectId": slug, "title": existing.title, "tickets": n, "created": False}

    db.add(
        Node(
            id=slug,
            project_id=slug,
            kind="project",
            title=title,
            data={"description": description} if description else {},
        )
    )
    created = 0
    for i, t in enumerate(tickets or []):
        tid = f"{slug}-{i + 1}"
        data = {"intent": t["intent"]} if t.get("intent") else {}
        db.add(
            Node(
                id=tid, project_id=slug, kind="ticket", title=t["title"],
                status="backlog", ordering=float(i + 1), data=data,
            )
        )
        db.add(Edge(id=f"has-{tid}", project_id=slug, src=slug, dst=tid, kind="has"))
        created += 1
    db.commit()
    return {"projectId": slug, "title": title, "tickets": created, "created": True}


def add_ticket(
    db: Session, project_id: str, title: str, intent: str = "", branch: str | None = None
) -> str | None:
    """Create a backlog ticket under the project node, appended at the end
    (`ordering` = max+1). Returns the new ticket id, or None if the project
    doesn't exist. `branch` anchors the branch=ticket rule (data.branch)."""
    project = _project_node(db, project_id)
    if project is None:
        return None
    existing = db.scalars(
        select(Node).where(Node.project_id == project_id, Node.kind == "ticket")
    ).all()
    tid = next_ticket_id(db, project_id)
    order = max((ticket_order(t) for t in existing), default=0.0) + 1
    data: dict = {}
    if intent:
        data["intent"] = intent
    if branch:
        data["branch"] = branch
    db.add(
        Node(
            id=tid, project_id=project_id, kind="ticket", title=title,
            status="backlog", ordering=order, data=data,
        )
    )
    db.add(Edge(id=f"has-{tid}", project_id=project_id, src=project.id, dst=tid, kind="has"))
    db.commit()
    return tid


def add_task(
    db: Session,
    project_id: str,
    ticket_id: str,
    title: str,
    intent: str = "",
    acceptance: list | None = None,
) -> str | None:
    """Create a backlog task under a ticket, appended at the end of the
    ticket's task list. Returns the new task id, or None if the ticket
    doesn't exist (or belongs to another project)."""
    ticket = db.get(Node, ticket_id)
    if ticket is None or ticket.kind != "ticket" or ticket.project_id != project_id:
        return None
    siblings = [
        n for n in neighbors(db, project_id, ticket_id, "out") if n.kind == "task"
    ]
    order = max((t.ordering or 0.0 for t in siblings), default=0.0) + 1
    tid = next_task_id(db, ticket_id)
    data: dict = {}
    if intent:
        data["intent"] = intent
    if acceptance:
        data["acceptance"] = acceptance
    db.add(
        Node(
            id=tid, project_id=project_id, kind="task", title=title,
            status="backlog", ordering=order, data=data,
        )
    )
    db.add(Edge(id=f"has-{tid}", project_id=project_id, src=ticket_id, dst=tid, kind="has"))
    db.commit()
    return tid


def set_task_status(db: Session, project_id: str, task_id: str, status: str) -> dict | None:
    """Move a task on the kanban. Rejects unknown statuses up front (the DB
    CHECK would too, but a clear error beats an IntegrityError)."""
    if status not in TASK_STATUSES:
        return {"ok": False, "error": f"invalid status: {status}"}
    node = db.get(Node, task_id)
    if node is None or node.kind != "task" or node.project_id != project_id:
        return None
    node.status = status
    db.commit()
    return {"ok": True, "taskId": task_id, "status": status}


def set_active_ticket(db: Session, project_id: str, ticket_id: str) -> bool:
    """Pin the project's active ticket (data.active_ticket on the project
    node) — the explicit override that beats branch inference (anchor rule)."""
    project = _project_node(db, project_id)
    ticket = db.get(Node, ticket_id)
    if project is None or ticket is None or ticket.kind != "ticket" \
            or ticket.project_id != project_id:
        return False
    project.data = {**(project.data or {}), "active_ticket": ticket_id}
    db.commit()
    return True


def resolve_ticket(db: Session, project_id: str, branch: str | None) -> Node | None:
    """The ticket the current work belongs to. Precedence (anchor rule):
    explicit active_ticket override > branch match (data.branch == branch).
    branch=None (detached HEAD / main) never infers from branch."""
    project = _project_node(db, project_id)
    if project is None:
        return None
    override = (project.data or {}).get("active_ticket")
    if override:
        t = db.get(Node, override)
        if t is not None and t.kind == "ticket":
            return t
    if branch in (None, "main", "master"):
        return None
    tickets = db.scalars(
        select(Node).where(Node.project_id == project_id, Node.kind == "ticket")
    ).all()
    return next((t for t in tickets if (t.data or {}).get("branch") == branch), None)


def list_tickets(db: Session, project_id: str, status: str | None = None) -> list[dict]:
    """Backlog-ordered ticket summaries; optional status filter."""
    tickets = db.scalars(
        select(Node).where(Node.project_id == project_id, Node.kind == "ticket")
    ).all()
    if status is not None:
        tickets = [t for t in tickets if t.status == status]
    return [
        {
            "id": t.id, "title": t.title, "status": t.status,
            "ordering": ticket_order(t), "branch": (t.data or {}).get("branch"),
        }
        for t in sorted(tickets, key=ticket_order)
    ]


def set_ticket_status(db: Session, project_id: str, ticket_id: str, status: str) -> dict | None:
    """Coarse ticket status (same 5-value enum as tasks; display status on the
    board is usually derived from child tasks — this is the manual override)."""
    if status not in TASK_STATUSES:
        return {"ok": False, "error": f"invalid status: {status}"}
    node = db.get(Node, ticket_id)
    if node is None or node.kind != "ticket" or node.project_id != project_id:
        return None
    node.status = status
    db.commit()
    return {"ok": True, "ticketId": ticket_id, "status": status}


def reprioritize(db: Session, project_id: str, ticket_id: str, before: str | None = None) -> dict | None:
    """Move a ticket in the backlog: before another ticket (midpoint ordering —
    reorder = one value change, no renumbering), or to the end when `before`
    is None."""
    ticket = db.get(Node, ticket_id)
    if ticket is None or ticket.kind != "ticket" or ticket.project_id != project_id:
        return None
    others = [
        t for t in db.scalars(
            select(Node).where(Node.project_id == project_id, Node.kind == "ticket")
        ).all()
        if t.id != ticket_id
    ]
    if before is None:
        ticket.ordering = max((ticket_order(t) for t in others), default=0.0) + 1
    else:
        target = db.get(Node, before)
        if target is None or target.kind != "ticket" or target.project_id != project_id:
            return {"ok": False, "error": f"unknown before ticket: {before}"}
        target_pos = ticket_order(target)
        preceding = [ticket_order(t) for t in others if ticket_order(t) < target_pos]
        floor = max(preceding, default=target_pos - 2)
        ticket.ordering = (floor + target_pos) / 2
    db.commit()
    return {"ok": True, "ticketId": ticket_id, "ordering": ticket.ordering}


def block_task(db: Session, project_id: str, task_id: str, reason: str,
               blocked_by: str | None = None) -> dict | None:
    """Mark a task blocked (reason on data; previous status saved for the
    unblock round-trip). `blocked_by` adds a Task→Task `blocks` edge."""
    node = db.get(Node, task_id)
    if node is None or node.kind != "task" or node.project_id != project_id:
        return None
    node.data = {
        **(node.data or {}),
        "reason": reason,
        "prev_status": node.status,
    }
    node.status = "blocked"
    if blocked_by is not None and db.get(Node, blocked_by) is not None:
        edge_id = f"blocks:{blocked_by}:{task_id}"
        if db.get(Edge, edge_id) is None:
            db.add(Edge(id=edge_id, project_id=project_id,
                        src=blocked_by, dst=task_id, kind="blocks"))
    db.commit()
    return {"ok": True, "taskId": task_id, "status": "blocked"}


def unblock_task(db: Session, project_id: str, task_id: str) -> dict | None:
    """Round-trip restore: previous status back (default backlog), reason
    cleared, incoming `blocks` edges removed."""
    node = db.get(Node, task_id)
    if node is None or node.kind != "task" or node.project_id != project_id:
        return None
    data = dict(node.data or {})
    node.status = data.pop("prev_status", None) or "backlog"
    data.pop("reason", None)
    node.data = data
    for e in db.scalars(
        select(Edge).where(Edge.project_id == project_id, Edge.dst == task_id,
                           Edge.kind == "blocks")
    ).all():
        db.delete(e)
    db.commit()
    return {"ok": True, "taskId": task_id, "status": node.status}


def link_file(db: Session, project_id: str, task_id: str, path: str,
              as_test: bool = False) -> dict | None:
    """Manually link a code/test file to a task — the correction path beside
    the automatic diff ingest (same synthetic ids, so they merge)."""
    task = db.get(Node, task_id)
    if task is None or task.kind != "task" or task.project_id != project_id:
        return None
    node_id = f"{'test' if as_test else 'cr'}:{path}"
    if db.get(Node, node_id) is None:
        db.add(Node(id=node_id, project_id=project_id,
                    kind="test" if as_test else "code", title=path))
    edge_id = f"{'tested_by' if as_test else 'touch'}:{task_id}:{path}"
    if db.get(Edge, edge_id) is None:
        db.add(Edge(id=edge_id, project_id=project_id, src=task_id, dst=node_id,
                    kind="tested_by" if as_test else "touches"))
    db.commit()
    return {"ok": True, "nodeId": node_id, "edgeId": edge_id}


def get_ticket(db: Session, project_id: str, ticket_id: str) -> dict | None:
    """One ticket with its tasks (ordered), decisions, and touched files."""
    ticket = db.get(Node, ticket_id)
    if ticket is None or ticket.kind != "ticket" or ticket.project_id != project_id:
        return None
    tasks = sorted(
        (n for n in neighbors(db, project_id, ticket_id, "out") if n.kind == "task"),
        key=lambda t: t.ordering or 0.0,
    )
    task_rows, decisions, files = [], [], []
    for t in tasks:
        outs = neighbors(db, project_id, t.id, "out")
        decisions.extend(
            {"id": d.id, "title": d.title} for d in outs if d.kind == "decision"
        )
        files.extend(f.title for f in outs if f.kind in ("code", "test"))
        task_rows.append({"id": t.id, "title": t.title, "status": t.status,
                          "ordering": t.ordering})
    return {
        "id": ticket.id, "title": ticket.title, "status": ticket.status,
        "branch": (ticket.data or {}).get("branch"),
        "intent": (ticket.data or {}).get("intent"),
        "tasks": task_rows, "decisions": decisions, "files": sorted(set(files)),
    }


def seed_graph(db: Session, project_id: str, nodes: list[dict], edges: list[dict]) -> None:
    """Bulk-load a graph (tests/fixtures)."""
    for n in nodes:
        db.add(
            Node(
                id=n["id"],
                project_id=project_id,
                kind=n["kind"],
                title=n.get("title"),
                status=n.get("status"),
                ordering=n.get("ordering"),
                content=n.get("content"),
                data=n.get("data", {}),
            )
        )
    for e in edges:
        db.add(Edge(id=e["id"], project_id=project_id, src=e["from"], dst=e["to"], kind=e["kind"]))
    db.commit()


def delete_project(db: Session, project_id: str) -> dict | None:
    """Delete ALL graph rows scoped to a project. Returns {ticketIds, nodes,
    edges} so the caller can also drop derived artifacts (embeddings, exported
    md); None if the project doesn't exist."""
    project = _project_node(db, project_id)
    if project is None:
        return None
    ticket_ids = [
        t.id
        for t in db.scalars(
            select(Node).where(Node.project_id == project_id, Node.kind == "ticket")
        ).all()
    ]
    nodes = db.scalars(select(Node).where(Node.project_id == project_id)).all()
    edges = db.scalars(select(Edge).where(Edge.project_id == project_id)).all()
    counts = {"nodes": len(nodes), "edges": len(edges)}
    for e in edges:
        db.delete(e)
    for n in nodes:
        db.delete(n)
    db.commit()
    return {"ticketIds": ticket_ids, **counts}


def list_projects(db: Session) -> list[dict]:
    """One summary row per project node — the portfolio view."""
    projects = db.scalars(select(Node).where(Node.kind == "project")).all()
    out: list[dict] = []
    for p in projects:
        tickets = db.scalars(
            select(Node).where(Node.project_id == p.project_id, Node.kind == "ticket")
        ).all()
        tasks = db.scalars(
            select(Node).where(Node.project_id == p.project_id, Node.kind == "task")
        ).all()
        out.append(
            {
                "projectId": p.project_id,
                "title": p.title,
                "description": (p.data or {}).get("description"),
                "tickets": len(tickets),
                "tasks": len(tasks),
                "review": sum(1 for t in tasks if t.status == "review"),
            }
        )
    return out


def set_project_meta(
    db: Session,
    project_id: str,
    title: str | None = None,
    description: str | None = None,
) -> dict | None:
    """Update a project's title and/or description. None leaves the field
    unchanged; a blank description clears it. None result = unknown project."""
    p = _project_node(db, project_id)
    if p is None:
        return None
    if title is not None and title.strip():
        p.title = title.strip()
    if description is not None:
        data = dict(p.data or {})
        d = description.strip()
        if d:
            data["description"] = d
        else:
            data.pop("description", None)
        p.data = data  # reassign so SQLAlchemy tracks the JSON change
    db.commit()
    return {"projectId": project_id, "title": p.title, "description": (p.data or {}).get("description")}


def save_layout(db: Session, project_id: str, positions: dict[str, dict]) -> int:
    """Persist map node positions as `data.pos = {x, y}`. Ignores unknown or
    foreign node ids and malformed coords. Returns #updated."""
    updated = 0
    for node_id, pos in positions.items():
        node = db.get(Node, node_id)
        if node is None or node.project_id != project_id:
            continue
        try:
            x, y = float(pos["x"]), float(pos["y"])
        except (KeyError, TypeError, ValueError):
            continue
        node.data = {**(node.data or {}), "pos": {"x": x, "y": y}}
        updated += 1
    db.commit()
    return updated


def get_graph(db: Session, project_id: str) -> dict:
    """The full {nodes, edges} for a project — the shared source for the map,
    the board, and the MCP get_graph tool. Excludes `content` (long-form)."""
    nodes = db.scalars(select(Node).where(Node.project_id == project_id)).all()
    edges = db.scalars(select(Edge).where(Edge.project_id == project_id)).all()
    return {
        "nodes": [
            {
                "id": n.id, "kind": n.kind, "title": n.title, "status": n.status,
                "ordering": n.ordering, "data": n.data,
            }
            for n in nodes
        ],
        "edges": [{"id": e.id, "from": e.src, "to": e.dst, "kind": e.kind} for e in edges],
    }


def neighbors(db: Session, project_id: str, node_id: str, direction: str) -> list[Node]:
    ids: set[str] = set()
    edges = db.scalars(select(Edge).where(Edge.project_id == project_id)).all()
    for e in edges:
        if direction in ("out", "both") and e.src == node_id:
            ids.add(e.dst)
        if direction in ("in", "both") and e.dst == node_id:
            ids.add(e.src)
    return [db.get(Node, i) for i in ids if db.get(Node, i)]


def task_detail(db: Session, project_id: str, task_id: str) -> dict:
    """Everything the review surface needs for one task: the node, its diff
    (captured at commit time on data.diff, else touched-file paths), the linked
    decision, and the created code/test link ids."""
    node = db.get(Node, task_id)
    if node is None:  # stale/deleted id -> empty detail, not an error
        return {"node": None, "diff": [], "decision": None, "acceptance": [],
                "createdNodeIds": [], "createdEdgeIds": []}
    out_nodes = neighbors(db, project_id, task_id, "out")
    touched = [n for n in out_nodes if n.kind == "code"]
    decision = next(
        (n.content or n.title for n in out_nodes if n.kind == "decision"), None
    )
    stored = (node.data or {}).get("diff")
    diff = stored if stored else [{"path": c.title, "patch": ""} for c in touched]
    return {
        "node": {
            "id": node.id, "kind": node.kind, "title": node.title,
            "status": node.status, "data": node.data,
        },
        "diff": diff,
        "decision": decision,
        "acceptance": (node.data or {}).get("acceptance", []),
        "createdNodeIds": [c.id for c in touched],
        "createdEdgeIds": [
            e.id
            for e in db.scalars(
                select(Edge).where(Edge.project_id == project_id, Edge.src == task_id)
            ).all()
        ],
    }


def owning_path(db: Session, project_id: str, node_id: str) -> list[str]:
    """The containment chain from a node up to its project (code→task→ticket→project)."""
    order = ["code", "task", "ticket", "project"]
    path = [node_id]
    cur = db.get(Node, node_id)
    if cur is None:
        return path
    idx = order.index(cur.kind) if cur.kind in order else 0
    for i in range(idx, len(order) - 1):
        parents = [p for p in neighbors(db, project_id, path[-1], "in") if p.kind == order[i + 1]]
        if not parents:
            break
        path.append(parents[0].id)
    return path
