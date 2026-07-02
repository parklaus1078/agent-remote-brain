from brain_core.embeddings import DeterministicEmbeddings
from brain_core.knowledge import recall, remember
from brain_core.memory import MemoryStore
from brain_core.models import Edge, Node
from brain_core.store import add_task, add_ticket, create_project


def _memory():
    return MemoryStore(DeterministicEmbeddings())


def test_remember_creates_node_and_indexes(session):
    create_project(session, "p", "P")
    m = _memory()
    out = remember(session, m, "p", "We will use Postgres as the single source of truth.")
    assert out["ok"] and out["id"] == "decision:p:1" and out["indexedChunks"] == 1
    node = session.get(Node, "decision:p:1")
    assert node.kind == "decision"
    assert node.title == "We will use Postgres as the single source of truth."[:80]
    assert "single source" in node.content
    hits = recall(session, m, "single source of truth", project_id="p")
    assert hits and hits[0]["metadata"]["node_id"] == "decision:p:1"


def test_remember_refs_create_decided_edges(session):
    create_project(session, "p", "P")
    tid = add_ticket(session, "p", "T")
    task = add_task(session, "p", tid, "impl")
    m = _memory()
    out = remember(session, m, "p", "decided X", refs=[task, "nonexistent"])
    edge = session.get(Edge, f"decided:{task}:{out['id']}")
    assert edge is not None and edge.kind == "decided"
    # unknown ref skipped, not fatal
    assert session.query(Edge).filter(Edge.kind == "decided").count() == 1


def test_remember_rejects_bad_input(session):
    create_project(session, "p", "P")
    m = _memory()
    assert remember(session, m, "p", "x", kind="task")["ok"] is False
    assert remember(session, m, "p", "   ")["ok"] is False


def test_recall_drops_dangling_and_scopes_project(session):
    create_project(session, "p", "P")
    create_project(session, "q", "Q")
    m = _memory()
    remember(session, m, "p", "shared topic decision in p")
    remember(session, m, "q", "shared topic decision in q")
    only_p = recall(session, m, "shared topic decision", project_id="p", k=5)
    assert only_p and all(h["metadata"]["project_id"] == "p" for h in only_p)

    # delete the node behind a hit -> the hit is dropped (dangling)
    session.delete(session.get(Node, "decision:p:1"))
    session.commit()
    assert recall(session, m, "shared topic decision", project_id="p", k=5) == []


def test_reindex_shrink_leaves_no_stale_chunks(session):
    """NFR2 delete-then-reinsert: shrinking content must remove trailing chunks."""
    create_project(session, "p", "P")
    m = _memory()
    long_text = "unique-marker-alpha. " + ("filler sentence here. " * 120)  # multi-chunk
    remember(session, m, "p", long_text)
    node = session.get(Node, "decision:p:1")

    from brain_core.knowledge import reindex_node

    node.content = "short now."
    session.commit()
    n = reindex_node(session, m, node)
    assert n == 1
    stale = [i for i in m.store.store if i.startswith("decision:p:1:")]
    assert stale == ["decision:p:1:0"]  # trailing chunks gone
    # k-NN still returns SOME nearest neighbor — the contract is that the stale
    # CONTENT is unfindable, not that the result set is empty.
    hits = recall(session, m, "unique-marker-alpha", project_id="p")
    assert all("unique-marker-alpha" not in h["text"] for h in hits)


def test_reindex_failure_marks_pending_not_raises(session, monkeypatch):
    create_project(session, "p", "P")
    m = _memory()

    def boom(*a, **k):
        raise RuntimeError("vector store down")

    monkeypatch.setattr(m.store, "add_documents", boom)
    out = remember(session, m, "p", "graph truth must survive")
    assert out["ok"] and out["indexedChunks"] == 0  # graph write survived
    node = session.get(Node, out["id"])
    assert node.data.get("reindex_pending") is True
    assert node.content == "graph truth must survive"
