from brain_core.diff_ingest import _is_test_path, apply_diff, parse_diff
from brain_core.models import Edge, Node
from brain_core.store import create_project, get_graph

DIFF = """\
diff --git a/src/very/deep/nested/module/path/that/keeps/going/forever/impl.py b/src/very/deep/nested/module/path/that/keeps/going/forever/impl.py
new file mode 100644
--- /dev/null
+++ b/src/very/deep/nested/module/path/that/keeps/going/forever/impl.py
@@ -0,0 +1,2 @@
+def f():
+    return 1
diff --git a/tests/test_impl.py b/tests/test_impl.py
new file mode 100644
--- /dev/null
+++ b/tests/test_impl.py
@@ -0,0 +1,2 @@
+def test_f():
+    assert True
"""


def test_is_test_path_matrix():
    yes = ["tests/test_x.py", "__tests__/x.ts", "test_x.py", "x_test.py",
           "Shell.test.tsx", "x.spec.ts", "pkg/tests/helper.py"]
    no = ["contests/x.py", "detest_thing.py", "src/impl.py", "attest.py"]
    assert all(_is_test_path(p) for p in yes)
    assert not any(_is_test_path(p) for p in no)


def test_parse_diff_sorted_and_counts():
    files = parse_diff(DIFF)
    assert [f.path for f in files] == sorted(f.path for f in files)
    impl = next(f for f in files if f.path.endswith("impl.py"))
    assert impl.added == 2 and impl.removed == 0 and "+def f():" in impl.patch


def test_apply_diff_splits_code_and_test(session):
    create_project(session, "p", "P", tickets=[{"title": "T"}])
    out = apply_diff(session, "p", "p-1-s1", "abc123", DIFF)
    kinds = {n["id"]: n["kind"] for n in get_graph(session, "p")["nodes"]}
    assert kinds["test:tests/test_impl.py"] == "test"
    code_id = next(i for i in out["createdNodeIds"] if i.startswith("cr:"))
    assert kinds[code_id] == "code"
    edge_kinds = {e["id"]: e["kind"] for e in get_graph(session, "p")["edges"]}
    assert edge_kinds[f"tested_by:p-1-s1:tests/test_impl.py"] == "tested_by"


def test_apply_diff_idempotent_and_long_ids(session):
    create_project(session, "p", "P", tickets=[{"title": "T"}])
    first = apply_diff(session, "p", "p-1-s1", "abc123", DIFF)
    assert any(len(i) > 64 for i in first["createdNodeIds"])  # NFR4 shape
    before_nodes = session.query(Node).count()
    before_edges = session.query(Edge).count()
    second = apply_diff(session, "p", "p-1-s1", "abc123", DIFF)
    assert second == first  # identical idempotent return
    assert session.query(Node).count() == before_nodes  # no duplicate rows
    assert session.query(Edge).count() == before_edges


def test_apply_diff_retouch_updates_commit(session):
    create_project(session, "p", "P", tickets=[{"title": "T"}])
    apply_diff(session, "p", "p-1-s1", "sha-one", DIFF)
    apply_diff(session, "p", "p-1-s2", "sha-two", DIFF)  # a later task, same files
    node = session.get(Node, "test:tests/test_impl.py")
    assert node.data["commit"] == "sha-two"  # latest commit kept on the node
