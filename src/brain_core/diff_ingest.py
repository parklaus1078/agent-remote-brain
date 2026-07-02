"""Commit diff → graph — code/test nodes + touches/tested_by edges.

Lifted from agent-system-v3 graph/diff_ingest.py; `apply_step_diff(step_id,…)`
generalized to `apply_diff(source_id,…)` (the edge src — normally a task id).
This is the guts of the PostToolUse(git commit) hook (brain record-commit).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy.orm import Session
from unidiff import PatchSet

from .models import Edge, Node

# A touched file is a TEST (kind="test") when it lives under a tests/__tests__
# dir, or is named test_*.py / *_test.py / *.test.* / *.spec.* — otherwise it's
# code. Matches: tests/test_x.py, __tests__/x.ts, test_x.py, x_test.py,
# Shell.test.tsx, x.spec.ts. Rejects: contests/x.py, detest_thing.py.
_TEST_RE = re.compile(
    r"(^|/)(tests|__tests__)/|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$"
)


def _is_test_path(path: str) -> bool:
    return bool(_TEST_RE.search(path))


@dataclass(frozen=True)
class TouchedFile:
    path: str
    added: int
    removed: int
    patch: str  # the per-file unified diff (so a review UI can render real content)


def parse_diff(diff_text: str) -> list[TouchedFile]:
    """One TouchedFile per file in a unified diff, sorted by path (deterministic)."""
    patch = PatchSet(diff_text)
    out: list[TouchedFile] = []
    for f in patch:
        path = f.path  # unidiff strips a/ b/; new files use the target path
        out.append(TouchedFile(path=path, added=f.added, removed=f.removed, patch=str(f)))
    return sorted(out, key=lambda t: t.path)


def apply_diff(
    db: Session, project_id: str, source_id: str, commit_sha: str, diff_text: str
) -> dict:
    """Upsert code nodes (cr:{path}) / test nodes (test:{path}) + touches /
    tested_by edges keyed on (source, path), so re-applying the same
    (source, commit, diff) is a no-op in the DB. The return is the full set
    this diff maps to — identical on every re-apply (idempotent)."""
    node_ids: list[str] = []
    edge_ids: list[str] = []
    for tf in parse_diff(diff_text):
        # A test file becomes a `test` node linked by `tested_by`; everything
        # else is `code` linked by `touches`. Mutually exclusive.
        is_test = _is_test_path(tf.path)
        node_id = f"{'test' if is_test else 'cr'}:{tf.path}"
        existing = db.get(Node, node_id)
        if existing is None:
            db.add(
                Node(
                    id=node_id,
                    project_id=project_id,
                    kind="test" if is_test else "code",
                    title=tf.path,
                    data={"commit": commit_sha},
                )
            )
        else:
            # a later task touched the same file — keep the latest commit on the node
            existing.data = {**(existing.data or {}), "commit": commit_sha}
        node_ids.append(node_id)
        edge_id = f"{'tested_by' if is_test else 'touch'}:{source_id}:{tf.path}"
        if db.get(Edge, edge_id) is None:
            db.add(
                Edge(
                    id=edge_id,
                    project_id=project_id,
                    src=source_id,
                    dst=node_id,
                    kind="tested_by" if is_test else "touches",
                )
            )
        edge_ids.append(edge_id)
    db.commit()
    return {"createdNodeIds": node_ids, "createdEdgeIds": edge_ids}
