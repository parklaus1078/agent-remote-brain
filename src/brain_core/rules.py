"""Coding/planning rules — global default + per-project override, size-guarded merge.

Lifted from agent-system-v3 services/governance.py (the Rules half only; the
model-routing/autonomy half is stripped — a single fixed brain needs neither).
Global rules live in the settings table; project overrides on the project
node's data.rules. The merged text is what session-context injects.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Node, Setting

logger = logging.getLogger("brain.rules")

# Token-cost backstop, not a hard limit: past this the merged rules text is
# truncated with a marker + a WARNING.
MAX_RULES_CHARS = 20_000

_RULES_KEY = "rules.global"
# src/brain_core/rules.py -> parents[2] == repo root
_CODING_SEED_PATH = (
    Path(__file__).resolve().parents[2] / "docs" / "braindumps" / "general_coding_rules.md"
)
_EMPTY_RULES = {"coding": "", "planning": ""}


def _get_setting(db: Session, key: str) -> dict | None:
    row = db.get(Setting, key)
    return dict(row.value) if row and row.value else None


def _put_setting(db: Session, key: str, value: dict) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value
    db.commit()


def _project_node(db: Session, pid: str) -> Node | None:
    return db.scalars(
        select(Node).where(Node.project_id == pid, Node.kind == "project")
    ).first()


@lru_cache(maxsize=1)
def _seed_coding_rules() -> str:
    """The shipped general_coding_rules.md as the global coding-rules default.
    Cached: a static repo file, read at most once per process."""
    try:
        return _CODING_SEED_PATH.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # missing OR mis-encoded -> degrade, don't crash
        logger.warning("coding-rules seed unreadable at %s", _CODING_SEED_PATH)
        return ""


def get_global_rules(db: Session) -> dict:
    """Global {coding, planning}. Unsaved -> coding defaults to the shipped
    general_coding_rules.md (planning empty). PURE READ — the default is
    computed, not persisted; set_global_rules is what persists."""
    stored = _get_setting(db, _RULES_KEY)
    if stored is None:
        return {"coding": _seed_coding_rules(), "planning": ""}
    return {"coding": stored.get("coding", ""), "planning": stored.get("planning", "")}


def set_global_rules(db: Session, coding: str | None = None, planning: str | None = None) -> dict:
    """Update global rules. A None field is left unchanged."""
    cur = get_global_rules(db)
    if coding is not None:
        cur["coding"] = coding
    if planning is not None:
        cur["planning"] = planning
    _put_setting(db, _RULES_KEY, cur)
    return cur


def get_project_rules(db: Session, pid: str) -> dict:
    """The project's rules override (project node data.rules); empty = none."""
    p = _project_node(db, pid)
    r = (p.data or {}).get("rules") if p else None
    r = r or {}
    return {"coding": r.get("coding", ""), "planning": r.get("planning", "")}


def set_project_rules(
    db: Session, pid: str, coding: str | None = None, planning: str | None = None
) -> dict | None:
    """Set the project's rules override. None result = unknown project."""
    p = _project_node(db, pid)
    if p is None:
        return None
    data = dict(p.data or {})
    rules = dict(data.get("rules") or {})
    if coding is not None:
        rules["coding"] = coding
    if planning is not None:
        rules["planning"] = planning
    data["rules"] = rules
    p.data = data  # reassign so SQLAlchemy tracks the JSON change
    db.commit()
    return {"coding": rules.get("coding", ""), "planning": rules.get("planning", "")}


def _guard(text: str) -> str:
    if len(text) > MAX_RULES_CHARS:
        logger.warning(
            "rules text %d chars exceeds guard %d — truncating", len(text), MAX_RULES_CHARS
        )
        return text[:MAX_RULES_CHARS] + "\n\n[... rules truncated: exceeded size guard ...]"
    return text


def _merge_rule(global_text: str, project_text: str) -> str:
    """Global default + project override appended (both apply), size-guarded.
    The override is the POINT of the feature, so it is never dropped first:
    over budget, the GLOBAL segment is what gets truncated."""
    g = (global_text or "").strip()
    p = (project_text or "").strip()
    if not (g and p):
        return _guard(g or p)
    header = "\n\n# Project-specific rules\n"
    budget = MAX_RULES_CHARS - len(header) - len(p)
    if budget <= 0:
        return _guard(p)  # the override alone is over budget -> guard the override itself
    if len(g) > budget:
        marker = "\n…[global rules truncated to preserve the project override]"
        logger.warning(
            "global rules truncated to preserve project override (guard=%d)", MAX_RULES_CHARS
        )
        g = g[: max(0, budget - len(marker))] + marker
    return f"{g}{header}{p}"


def resolve_rules(db: Session, pid: str | None) -> dict:
    """Effective {coding, planning} for a project: global default with the
    project override appended. pid=None -> global only."""
    g = get_global_rules(db)
    p = get_project_rules(db, pid) if pid else dict(_EMPTY_RULES)
    return {
        "coding": _merge_rule(g["coding"], p["coding"]),
        "planning": _merge_rule(g["planning"], p["planning"]),
    }
