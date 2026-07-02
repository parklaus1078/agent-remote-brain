"""Semantic memory (RAG) — chunk, embed, and retrieve knowledge text.

Lifted from agent-system-v3 services/memory.py + routers/memory.py wiring.
Changes: `index_decision` (Node-coupled) generalized to `index_record(text,
metadata)`; PGVector collection renamed to `brain_memory`; env gate renamed to
BRAIN_EMBEDDINGS. The vector store is a pure derived cache — the original text
lives on nodes.content (single source of truth), so it can always be rebuilt.
"""

from __future__ import annotations

from langchain_core.documents import Document
from langchain_core.vectorstores import InMemoryVectorStore
from langchain_text_splitters import RecursiveCharacterTextSplitter

from .config import DATABASE_URL, MEMORY_COLLECTION, embeddings_mode
from .embeddings import make_embeddings


class MemoryStore:
    """Embed knowledge TEXT (never the map) and retrieve a context packet.
    Tests use an in-memory store + DeterministicEmbeddings; production passes a
    PGVector store behind the same VectorStore interface."""

    def __init__(self, embeddings, store=None):
        self.embeddings = embeddings
        self.store = store or InMemoryVectorStore(embeddings)
        self.splitter = RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=80)

    def index_text(self, text: str, metadata: dict) -> int:
        docs = [
            Document(page_content=c, metadata=metadata)
            for c in self.splitter.split_text(text or "")
        ]
        if not docs:
            return 0
        # Stable per-node ids => re-indexing the same node UPSERTS instead of
        # appending duplicate vectors. Falls back to auto ids when the text
        # isn't tied to a node. (Shrunk content additionally needs the
        # delete-by-node pass — Phase 1 reindex contract.)
        node_id = metadata.get("node_id")
        ids = [f"{node_id}:{i}" for i in range(len(docs))] if node_id else None
        self.store.add_documents(docs, ids=ids)
        return len(docs)

    def index_record(self, text: str, metadata: dict) -> int:
        """Index one knowledge record (a decision/note node's content).
        Callers pass metadata={"project_id", "node_id", "kind"} so recall hits
        land back on the graph."""
        return self.index_text(text, metadata)

    def retrieve(self, query: str, k: int = 4) -> list[dict]:
        try:
            results = self.store.similarity_search_with_score(query, k=k)
        except ValueError:
            # langchain raises ValueError('NaN values found') if a stored vector
            # has zero norm. Degrade to "no hits" rather than erroring the caller.
            return []
        return [
            {"text": d.page_content, "metadata": d.metadata, "score": float(s)}
            for d, s in results
        ]

    def context_packet(self, query: str, k: int = 4) -> str:
        hits = self.retrieve(query, k)
        if not hits:
            return ""
        lines = ["## Relevant prior knowledge (RAG over LLM Wiki)"]
        for h in hits:
            tag = h["metadata"].get("wiki_path") or h["metadata"].get("node_id") or ""
            lines.append(f"- ({tag}) {h['text'][:280]}")
        return "\n".join(lines)


def _make_store(embeddings):
    """Real mode (real embeddings + Postgres) backs memory with PGVector so it
    persists; otherwise None -> in-memory store (tests, no Postgres needed).
    Gated on the SAME condition as make_embeddings (== 'huggingface') so demo
    embeddings are never persisted."""
    if embeddings_mode() == "huggingface" and DATABASE_URL.startswith("postgres"):
        from langchain_postgres import PGVector  # lazy: real-mode only

        return PGVector(
            embeddings=embeddings,
            collection_name=MEMORY_COLLECTION,
            connection=DATABASE_URL,
            use_jsonb=True,
        )
    return None


def _build_memory() -> MemoryStore:
    emb = make_embeddings()
    return MemoryStore(emb, _make_store(emb))


class _LazyMemory:
    """The single process-wide memory, built on FIRST use rather than at import —
    so the HuggingFace model is only loaded when memory is actually used. A
    failed build is NOT cached (next call retries)."""

    _inst: MemoryStore | None = None

    def _store(self) -> MemoryStore:
        if _LazyMemory._inst is None:
            _LazyMemory._inst = _build_memory()
        return _LazyMemory._inst

    def __getattr__(self, name):
        return getattr(self._store(), name)


MEMORY = _LazyMemory()
