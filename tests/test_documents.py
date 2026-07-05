"""document kind — external reference ingest + cross-project recall."""

from brain_core.embeddings import DeterministicEmbeddings
from brain_core.knowledge import ingest_document, ingest_path, recall, remember
from brain_core.memory import MemoryStore
from brain_core.models import Node
from brain_core.store import create_project, list_projects


def _memory():
    return MemoryStore(DeterministicEmbeddings())


def test_ingest_single_markdown(session, tmp_path):
    doc = tmp_path / "hooks-guide.md"
    doc.write_text("# Hooks\nPostToolUse fires after a tool completes.")
    m = _memory()
    out = ingest_document(session, m, str(doc))
    assert out["ok"] and out["id"] == f"doc:{doc.resolve()}"
    node = session.get(Node, out["id"])
    assert node.kind == "document" and node.project_id == "library"
    assert node.title == "hooks-guide.md"
    # the library project node was created so the viewer can list it
    assert any(p["projectId"] == "library" for p in list_projects(session))
    hits = recall(session, m, "PostToolUse fires when?")
    assert hits and hits[0]["metadata"]["kind"] == "document"


def test_document_hits_cross_project_scope(session, tmp_path):
    """Reference material must surface inside ANY project's scoped recall,
    while decisions stay project-scoped."""
    create_project(session, "app", "App")
    m = _memory()
    doc = tmp_path / "api-reference.md"
    doc.write_text("The rate limit is 50 requests per minute for tier one.")
    ingest_document(session, m, str(doc))  # -> library
    remember(session, m, "app", "We chose tier one for cost reasons.")

    hits = recall(session, m, "rate limit tier one requests", project_id="app", k=5)
    kinds = {h["metadata"]["kind"] for h in hits}
    assert "document" in kinds  # library doc crossed the project filter
    other_scoped = recall(session, m, "chose tier one cost", project_id="other", k=5)
    assert all(h["metadata"]["kind"] == "document" for h in other_scoped)  # decision didn't


def test_reingest_refreshes_not_duplicates(session, tmp_path):
    doc = tmp_path / "guide.md"
    doc.write_text("first version " * 200)  # multi-chunk
    m = _memory()
    first = ingest_document(session, m, str(doc))
    doc.write_text("second version, much shorter.")
    second = ingest_document(session, m, str(doc))
    assert first["id"] == second["id"]
    assert session.query(Node).filter(Node.kind == "document").count() == 1
    stale = [i for i in m.store.store if i.startswith(second["id"] + ":")]
    assert len(stale) == 1  # shrink left no trailing chunks (delete-then-reinsert)
    hits = recall(session, m, "second version")
    assert all("first version" not in h["text"] for h in hits)


def test_ingest_directory_walk_skips_junk(session, tmp_path):
    (tmp_path / "a.md").write_text("alpha doc content")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.txt").write_text("beta doc content")
    (tmp_path / "sub" / "c.py").write_text("print('not a document')")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "hidden.md").write_text("should be skipped")
    (tmp_path / "empty.md").write_text("   ")
    m = _memory()
    out = ingest_path(session, m, str(tmp_path))
    assert out["ingested"] == 2  # a.md + sub/b.txt
    assert out["skipped"] == 1  # empty.md
    assert session.query(Node).filter(Node.kind == "document").count() == 2


def test_ingest_rejects_bad_input(session, tmp_path):
    m = _memory()
    assert ingest_document(session, m, str(tmp_path / "nope.md"))["ok"] is False
    binary = tmp_path / "img.png"
    binary.write_bytes(b"\x89PNG")
    assert "unsupported" in ingest_document(session, m, str(binary))["error"]


def test_pdf_extraction_branch(session, tmp_path, monkeypatch):
    import brain_core.knowledge as k

    def fake_extract(path):
        assert str(path).endswith(".pdf")
        return "extracted pdf text about governance"

    monkeypatch.setattr(k, "_extract_text", fake_extract)
    pdf = tmp_path / "spec.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    m = _memory()
    out = ingest_document(session, m, str(pdf))
    assert out["ok"]
    assert "governance" in session.get(Node, out["id"]).content
