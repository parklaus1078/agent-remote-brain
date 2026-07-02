from brain_core.embeddings import DeterministicEmbeddings
from brain_core.memory import MemoryStore
from brain_core.models import Node
from brain_core.promotion import promote_node


def _node() -> Node:
    return Node(
        id="dec:p:1", project_id="p", kind="decision",
        title="Use Postgres", content="We decided to use Postgres as the single source.",
    )


def test_promote_node_writes_and_indexes(tmp_path):
    memory = MemoryStore(DeterministicEmbeddings())
    path = promote_node(_node(), memory, wiki_root=str(tmp_path))
    assert path is not None and path.endswith("brain-p-dec-p-1.md")  # colons sanitized
    text = open(path, encoding="utf-8").read()
    assert "type: decision" in text and "node_id: dec:p:1" in text
    assert "single source" in text
    assert memory.retrieve("single source")  # indexed on write


def test_promote_without_root_is_noop():
    memory = MemoryStore(DeterministicEmbeddings())
    assert promote_node(_node(), memory, wiki_root=None) is None
    assert memory.retrieve("single source") == []  # nothing indexed either


def test_promote_overwrite_is_idempotent(tmp_path):
    memory = MemoryStore(DeterministicEmbeddings())
    node = _node()
    first = promote_node(node, memory, wiki_root=str(tmp_path))
    node.content = "Updated decision text."
    second = promote_node(node, memory, wiki_root=str(tmp_path))
    assert first == second  # one file per node, overwritten
    assert "Updated decision" in open(second, encoding="utf-8").read()
