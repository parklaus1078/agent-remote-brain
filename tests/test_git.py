import subprocess

import pytest

from brain_core.git import (
    commit_all,
    current_branch,
    diff_of_commit,
    diff_since,
    head_sha,
)


@pytest.fixture()
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(tmp_path), "config", k, v], check=True)
    return str(tmp_path)


def test_head_sha_none_before_first_commit(repo):
    assert head_sha(repo) is None


def test_commit_all_and_diff_of_commit_root(repo, tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    sha = commit_all(repo, "first")
    assert sha and head_sha(repo) == sha
    assert "+x = 1" in diff_of_commit(repo, sha)  # root commit diffs vs empty tree
    assert commit_all(repo, "noop") is None  # clean tree -> no commit


def test_diff_of_commit_uses_parent_not_empty_tree(repo, tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    commit_all(repo, "first")
    (tmp_path / "b.py").write_text("y = 2\n")
    sha2 = commit_all(repo, "second")
    d = diff_of_commit(repo, sha2)
    assert "b.py" in d and "a.py" not in d  # only the commit's own change


def test_diff_since(repo, tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    base = commit_all(repo, "first")
    assert diff_since(repo, base) == ""  # nothing after base
    (tmp_path / "b.py").write_text("y = 2\n")
    commit_all(repo, "second")
    assert "b.py" in diff_since(repo, base)


def test_current_branch_and_detached(repo, tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    sha = commit_all(repo, "first")
    assert current_branch(repo) == "main"
    subprocess.run(["git", "-C", repo, "checkout", "-q", sha], check=True)
    assert current_branch(repo) is None  # detached HEAD -> no branch inference
