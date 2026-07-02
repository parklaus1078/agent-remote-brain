"""Id helpers — slugs and collision-safe ticket/task id generation.

Id conventions (v3-proven, kept so legacy and new rows coexist):
  project  = {slug}
  ticket   = {slug}-{n}          (auto-increment per project)
  task     = {ticket_id}-s{n}    (auto-increment per ticket)
  code     = cr:{path}   test = test:{path}   (synthetic, from diff ingest)
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Node

_TICKET_NUM_RE = re.compile(r"-t?(\d+)$")  # `t?` also reads legacy `-t{n}` ids
_TASK_NUM_RE = re.compile(r"-s(\d+)$")


def slugify(text: str, fallback: str = "project") -> str:
    """A URL-safe slug from arbitrary text. Non-ascii (e.g. Korean) collapses
    away, so a fallback keeps the slug non-empty; uniqueness is enforced
    separately at persist time (unique_slug)."""
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:40].strip("-") or fallback


def unique_slug(db: Session, base: str) -> str:
    """A project id free in the DB: `base`, else `base-2`, `base-3`, …"""
    base = base or "project"
    if db.get(Node, base) is None:
        return base
    i = 2
    while db.get(Node, f"{base}-{i}") is not None:
        i += 1
    return f"{base}-{i}"


def next_ticket_id(db: Session, project_id: str) -> str:
    """`{project_id}-{n}` where n = highest existing ticket number + 1."""
    existing = db.scalars(
        select(Node).where(Node.project_id == project_id, Node.kind == "ticket")
    ).all()
    nums = [int(m.group(1)) for t in existing if (m := _TICKET_NUM_RE.search(t.id))]
    n = (max(nums) + 1) if nums else 1
    tid = f"{project_id}-{n}"
    while db.get(Node, tid) is not None:  # belt-and-suspenders against a collision
        n += 1
        tid = f"{project_id}-{n}"
    return tid


def next_task_id(db: Session, ticket_id: str) -> str:
    """`{ticket_id}-s{n}` where n = highest existing task number + 1."""
    project_id = db.get(Node, ticket_id).project_id if db.get(Node, ticket_id) else ticket_id
    existing = db.scalars(
        select(Node).where(Node.project_id == project_id, Node.kind == "task")
    ).all()
    prefix = f"{ticket_id}-s"
    nums = [
        int(m.group(1))
        for t in existing
        if t.id.startswith(prefix) and (m := _TASK_NUM_RE.search(t.id))
    ]
    n = (max(nums) + 1) if nums else 1
    tid = f"{ticket_id}-s{n}"
    while db.get(Node, tid) is not None:
        n += 1
        tid = f"{ticket_id}-s{n}"
    return tid
