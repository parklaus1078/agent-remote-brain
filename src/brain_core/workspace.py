"""Project auto-detection from a working directory (FR1) — shared by the MCP
server and the brain CLI: git remote basename first (stable across clones),
else the directory name."""

from __future__ import annotations

import subprocess
from pathlib import Path

from sqlalchemy.orm import Session

from .ids import slugify
from .models import Node
from .store import create_project


def detect_name(cwd: str) -> str:
    """The project's human name for this checkout: `remote.origin.url`
    basename (minus .git) when set, else the directory name."""
    try:
        url = subprocess.run(
            ["git", "config", "--get", "remote.origin.url"],
            cwd=cwd, capture_output=True, text=True, check=True,
        ).stdout.strip()
    except subprocess.CalledProcessError:
        url = ""
    if url:
        return url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    return Path(cwd).resolve().name


def find_project(db: Session, cwd: str) -> Node | None:
    """The existing project node for this checkout, or None. READ-ONLY —
    enforcement paths must never create projects as a side effect."""
    slug = slugify(detect_name(cwd), fallback="project")
    node = db.get(Node, slug)
    if node is not None and node.kind == "project":
        return node
    return None


def ensure_project(db: Session, cwd: str) -> dict:
    """The project for this checkout, created if missing (MCP ensure_project)."""
    name = detect_name(cwd)
    slug = slugify(name, fallback="project")
    existing = find_project(db, cwd)
    if existing is not None:
        return {"id": slug, "title": existing.title, "created": False}
    out = create_project(db, slug, name)
    return {"id": slug, "title": name, "created": out["created"]}
