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
    exists (deleted project etc.) are dropped; optional project scoping.
    `document` hits (reference material — official docs, ingested PDFs) pass
    the project filter: references are useful everywhere."""
    # over-fetch when scoping so the post-filter can still fill k
    hits = memory.retrieve(query, k=k * 3 if project_id else k)
    out: list[dict] = []
    for h in hits:
        meta = h.get("metadata", {})
        scoped_out = project_id and meta.get("project_id") != project_id
        if scoped_out and meta.get("kind") != "document":
            continue
        node_id = meta.get("node_id")
        if node_id and db.get(Node, node_id) is None:
            continue  # dangling — the graph row is gone
        out.append(h)
        if len(out) >= k:
            break
    return out


# ── external reference documents ─────────────────────────────────────────────

_DOC_SUFFIXES = (".md", ".markdown", ".txt", ".rst", ".html", ".pdf")
LIBRARY_PROJECT = "library"  # default home for cross-project reference material


def _extract_text(path) -> str:
    """Plain text of a reference file. PDF via pypdf ([rag] extra); everything
    else is read as UTF-8 text (errors replaced — reference material, not code)."""
    from pathlib import Path

    p = Path(path)
    if p.suffix.lower() == ".pdf":
        from pypdf import PdfReader  # lazy: [rag] extra

        return "\n".join(page.extract_text() or "" for page in PdfReader(str(p)).pages)
    return p.read_text(encoding="utf-8", errors="replace")


def ingest_document(
    db: Session, memory, path: str, project_id: str = LIBRARY_PROJECT,
    title: str | None = None,
) -> dict:
    """Ingest ONE file as a `document` node + immediate indexing. Stable id
    `doc:{resolved path}` (mirrors cr:{path}), so re-ingesting a changed file
    reindexes it (delete-then-reinsert) instead of duplicating."""
    from pathlib import Path

    p = Path(path).expanduser().resolve()
    if not p.is_file():
        return {"ok": False, "error": f"not a file: {p}"}
    if p.suffix.lower() not in _DOC_SUFFIXES:
        return {"ok": False, "error": f"unsupported type: {p.suffix} (use {_DOC_SUFFIXES})"}
    try:
        text = _extract_text(p)
    except Exception as e:  # noqa: BLE001 — a bad file shouldn't crash a bulk ingest
        return {"ok": False, "error": f"extract failed: {e}"}
    if not text.strip():
        return {"ok": False, "error": "empty document"}

    # the target project must exist so the viewer can list it
    from .store import create_project

    create_project(db, project_id, project_id)  # idempotent no-op if present

    node_id = f"doc:{p}"
    node = db.get(Node, node_id)
    if node is None:
        node = Node(
            id=node_id, project_id=project_id, kind="document",
            title=title or p.name, content=text, data={"source": str(p)},
        )
        db.add(node)
    else:
        node.content = text  # refresh a re-ingested file
        if title:
            node.title = title
    db.commit()
    chunks = reindex_node(db, memory, node)
    return {"ok": True, "id": node_id, "indexedChunks": chunks}


def ingest_path(
    db: Session, memory, path: str, project_id: str = LIBRARY_PROJECT,
) -> dict:
    """Ingest a file OR walk a directory (e.g. an exported official-docs repo).
    Skips unsupported/empty/broken files instead of failing the batch."""
    from pathlib import Path

    p = Path(path).expanduser().resolve()
    if p.is_file():
        one = ingest_document(db, memory, str(p), project_id=project_id)
        return {"ok": one["ok"], "ingested": 1 if one["ok"] else 0,
                "skipped": 0 if one["ok"] else 1, "errors": [] if one["ok"] else [one["error"]]}
    if not p.is_dir():
        return {"ok": False, "ingested": 0, "skipped": 0, "errors": [f"no such path: {p}"]}
    ingested, skipped, errors = 0, 0, []
    for f in sorted(p.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in _DOC_SUFFIXES:
            continue
        if any(part.startswith(".") for part in f.relative_to(p).parts):
            continue  # .git 등 숨김 트리 제외
        out = ingest_document(db, memory, str(f), project_id=project_id)
        if out["ok"]:
            ingested += 1
        else:
            skipped += 1
            errors.append(f"{f.name}: {out['error']}")
    return {"ok": ingested > 0, "ingested": ingested, "skipped": skipped,
            "errors": errors[:10]}
