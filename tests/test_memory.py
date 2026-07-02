from brain_core.embeddings import DeterministicEmbeddings
from brain_core.memory import MemoryStore


def _memory() -> MemoryStore:
    return MemoryStore(DeterministicEmbeddings())


def test_index_record_and_retrieve_roundtrip():
    m = _memory()
    n = m.index_record(
        "We chose Postgres as the single source of truth.",
        {"project_id": "p", "node_id": "dec1", "kind": "decision"},
    )
    assert n == 1
    hits = m.retrieve("single source of truth", k=2)
    assert hits and hits[0]["metadata"]["node_id"] == "dec1"


def test_korean_text_yields_real_vectors_not_nan():
    # \w is Unicode: CJK must tokenize (an ASCII-only regex made all-zero
    # vectors -> NaN cosine -> 500s in v3).
    m = _memory()
    m.index_record("포스트그레스를 단일 원본으로 결정했다.", {"node_id": "dec-ko", "kind": "decision"})
    hits = m.retrieve("단일 원본 결정")
    assert hits and hits[0]["metadata"]["node_id"] == "dec-ko"


def test_empty_text_indexes_nothing():
    assert _memory().index_record("", {"node_id": "x"}) == 0


def test_retrieve_degrades_nan_to_empty(monkeypatch):
    m = _memory()

    def boom(query, k):
        raise ValueError("NaN values found")

    monkeypatch.setattr(m.store, "similarity_search_with_score", boom)
    assert m.retrieve("anything") == []


def test_reindex_same_node_upserts_not_duplicates():
    m = _memory()
    meta = {"node_id": "dec1", "kind": "decision"}
    m.index_record("first version of the decision", meta)
    m.index_record("second version of the decision", meta)
    hits = m.retrieve("version of the decision", k=10)
    assert len([h for h in hits if h["metadata"]["node_id"] == "dec1"]) == 1  # stable chunk ids


def test_context_packet_format_and_empty():
    m = _memory()
    assert m.context_packet("nothing indexed") == ""
    m.index_record("Ship the MVP first.", {"node_id": "dec2", "kind": "decision"})
    packet = m.context_packet("MVP")
    assert packet.startswith("## Relevant prior knowledge")
    assert "(dec2)" in packet
