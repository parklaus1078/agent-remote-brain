"""Markdown export (one-way, on-write) — Postgres → $BRAIN_WIKI_ROOT.

Lifted from agent-system-v3 services/promotion.py; the Node(kind='decision')
query is stripped — callers pass the node row (promote_node), so the pattern is
"write one file + index" per node, reusable by `brain sync-md` (Phase 3).
md files are a READ-ONLY mirror (hand edits are overwritten on next export).
"""

from __future__ import annotations

import logging
from pathlib import Path

from .config import wiki_root as _config_wiki_root

logger = logging.getLogger("brain.promotion")


def _wiki_dir(wiki_root: str | None) -> Path | None:
    """Resolve the wiki decisions dir, or None if no root is configured. We do
    NOT default to a real absolute path (a past default wrote into the user's
    actual second-brain) — export is skipped when unconfigured."""
    root = wiki_root or _config_wiki_root()
    if not root:
        return None
    d = Path(root) / "kay_second_brain" / "wiki" / "decisions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def promote_node(node, memory, wiki_root: str | None = None, index: bool = True) -> str | None:
    """Export ONE knowledge node (decision/note) to markdown and index it.
    Idempotent: one file per node (overwrite). Returns the written path, or
    None when no wiki root is configured (no-op — never touch a real vault
    unconfigured). `node` needs .id/.project_id/.kind/.title/.content.
    `index=False` skips indexing (the remember path already reindexed —
    delete-then-reinsert — before exporting)."""
    d = _wiki_dir(wiki_root)
    if d is None:
        logger.warning("md export skipped: BRAIN_WIKI_ROOT not set")
        return None
    body = node.content or node.title or ""
    safe_id = node.id.replace(":", "-").replace("/", "-")  # node ids may contain : and /
    path = d / f"brain-{node.project_id}-{safe_id}.md"
    path.write_text(
        f"---\ntype: {node.kind}\nsource: agent-remote-brain\nproject: {node.project_id}\n"
        f"node_id: {node.id}\n---\n\n# {node.title or node.kind}\n\n{body}\n",
        encoding="utf-8",
    )
    if index:
        memory.index_text(
            body,
            {
                "wiki_path": str(path),
                "node_id": node.id,
                "kind": node.kind,
                "project_id": node.project_id,
            },
        )
    return str(path)
