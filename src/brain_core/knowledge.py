"""Knowledge write/read path — remember (node + immediate reindex) and recall.

The reindex contract (NFR2, impl plan §6 P1): node-level reindexing is
DELETE-then-reinsert — stable chunk-id upserts alone leave stale trailing
chunks when content SHRINKS (fewer chunks than before), which would poison
recall. Embedding writes happen AFTER the graph commit: the vector store is a
derived cache, so a vector write failing must never roll back (or orphan) the
graph truth — failures are marked data.reindex_pending for a reconcile pass.
"""

from __future__ import annotations

import logging
import re

from langchain_core.vectorstores import InMemoryVectorStore
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .config import MEMORY_COLLECTION
from .config import wiki_root as config_wiki_root
from .models import Edge, Node

logger = logging.getLogger("brain.knowledge")

_KNOWLEDGE_KINDS = ("decision", "note")


def _next_knowledge_id(db: Session, project_id: str, kind: str) -> str:
    """`{kind}:{project}:{n}` — colon-style ids never collide with the ticket
    `-{n}` suffix grammar (impl plan appendix)."""
    existing = db.scalars(
        select(Node).where(Node.project_id == project_id, Node.kind == kind)
    ).all()
    pattern = re.compile(rf"^{kind}:{re.escape(project_id)}:(\d+)$")
    nums = [int(m.group(1)) for n in existing if (m := pattern.match(n.id))]
    return f"{kind}:{project_id}:{(max(nums) + 1) if nums else 1}"


def delete_node_chunks(db: Session, memory, node_id: str) -> None:
    """Remove every embedded chunk for a node — the delete half of the reindex
    contract. Branches on the backing store: the in-memory store exposes its
    dict; PGVector rows are deleted by cmetadata->>'node_id' (same DB, same
    session's engine — ix_embedding_node_id makes this cheap)."""
    store = memory.store
    if isinstance(store, InMemoryVectorStore):
        ids = [i for i in store.store if i.startswith(f"{node_id}:")]
        if ids:
            store.delete(ids)
        return
    db.execute(
        text(
            "DELETE FROM langchain_pg_embedding "
            "WHERE cmetadata->>'node_id' = :nid AND collection_id = "
            "(SELECT uuid FROM langchain_pg_collection WHERE name = :col)"
        ),
        {"nid": node_id, "col": MEMORY_COLLECTION},
    )
    db.commit()


def reindex_node(db: Session, memory, node: Node) -> int:
    """delete-then-reinsert one knowledge node's content. Failure never
    propagates (cache write) — the node is marked reindex_pending instead."""
    try:
        delete_node_chunks(db, memory, node.id)
        n = memory.index_record(
            node.content or "",
            {"project_id": node.project_id, "node_id": node.id, "kind": node.kind},
        )
    except Exception:  # noqa: BLE001 — a cache failure must not lose the graph write
        logger.exception("reindex failed for %s — marked pending", node.id)
        node.data = {**(node.data or {}), "reindex_pending": True}
        db.commit()
        return 0
    if (node.data or {}).get("reindex_pending"):
        data = dict(node.data)
        data.pop("reindex_pending", None)
        node.data = data
        db.commit()
    return n


def remember(
    db: Session,
    memory,
    project_id: str,
    text_: str,
    kind: str = "decision",
    title: str | None = None,
    refs: list[str] | None = None,
) -> dict:
    """Persist one knowledge record: node (content = full text) + `decided`
    edges from each ref (a task/ticket this knowledge belongs to) + immediate
    reindex. Returns {id, indexedChunks}."""
    if kind not in _KNOWLEDGE_KINDS:
        return {"ok": False, "error": f"invalid kind: {kind}"}
    if not (text_ or "").strip():
        return {"ok": False, "error": "empty text"}
    node_id = _next_knowledge_id(db, project_id, kind)
    node = Node(
        id=node_id,
        project_id=project_id,
        kind=kind,
        title=(title or text_.strip().splitlines()[0][:80]),
        content=text_,
    )
    db.add(node)
    for ref in refs or []:
        if db.get(Node, ref) is None:  # unknown ref — skip, don't fail the write
            logger.warning("remember: unknown ref %s skipped", ref)
            continue
        db.add(
            Edge(
                id=f"decided:{ref}:{node_id}", project_id=project_id,
                src=ref, dst=node_id, kind="decided",
            )
        )
    db.commit()  # graph truth first …
    chunks = reindex_node(db, memory, node)  # … then the derived cache
    # on-write md export (FR9): one file per node, only when a vault is
    # configured (guarded here so the common unset case stays log-silent);
    # indexing skipped (reindex_node just did it).
    exported = None
    if config_wiki_root():
        from .promotion import promote_node

        exported = promote_node(node, memory, index=False)
    return {"ok": True, "id": node_id, "indexedChunks": chunks,
            "exported": exported}


def recall(
    db: Session, memory, query: str, project_id: str | None = None, k: int = 5
) -> list[dict]:
    """Semantic search over remembered knowledge. Hits whose node no longer
    exists (deleted project etc.) are dropped; optional project scoping."""
    # over-fetch when scoping so the post-filter can still fill k
    hits = memory.retrieve(query, k=k * 3 if project_id else k)
    out: list[dict] = []
    for h in hits:
        meta = h.get("metadata", {})
        if project_id and meta.get("project_id") != project_id:
            continue
        node_id = meta.get("node_id")
        if node_id and db.get(Node, node_id) is None:
            continue  # dangling — the graph row is gone
        out.append(h)
        if len(out) >= k:
            break
    return out
