"""Git plumbing for diff capture — lifted verbatim from agent-system-v3 git/repo.py.

`diff_of_commit` is the record-commit hook's first-class path (parent vs HEAD;
only a true root commit falls back to the empty tree — diffing an existing repo
against the empty tree would link the whole tree to one task).
"""

from __future__ import annotations

import subprocess

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's well-known empty tree


def _git(repo_dir: str, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def commit_all(repo_dir: str, message: str) -> str | None:
    """Stage + commit everything. Returns the new commit sha, or None when the
    working tree had no changes (kept for fixture/seed use — hooks fire AFTER a
    commit, so they never author one)."""
    _git(repo_dir, "add", "-A")
    if not _git(repo_dir, "status", "--porcelain").strip():
        return None
    _git(repo_dir, "commit", "-q", "-m", message)
    return _git(repo_dir, "rev-parse", "HEAD").strip()


def diff_of_commit(repo_dir: str, sha: str) -> str:
    """Unified diff of one commit against its first parent (empty tree for a
    root commit)."""
    parents = _git(repo_dir, "rev-list", "--parents", "-n", "1", sha).split()
    base = parents[1] if len(parents) > 1 else EMPTY_TREE
    return _git(repo_dir, "diff", base, sha)


def head_sha(repo_dir: str) -> str | None:
    """The current HEAD commit sha, or None if the repo has no commits yet."""
    try:
        return _git(repo_dir, "rev-parse", "--verify", "-q", "HEAD").strip() or None
    except subprocess.CalledProcessError:
        return None


def current_branch(repo_dir: str) -> str | None:
    """The checked-out branch name, or None when detached (rebase/bisect/CI
    checkout) — callers treat detached like main: no branch→ticket inference.
    symbolic-ref (not rev-parse --abbrev-ref) because it also answers on an
    UNBORN branch (freshly created, zero commits) instead of erroring."""
    try:
        name = _git(repo_dir, "symbolic-ref", "--short", "-q", "HEAD").strip()
    except subprocess.CalledProcessError:
        return None  # detached HEAD
    return name or None


def diff_since(repo_dir: str, base: str | None) -> str:
    """Unified diff of everything committed from `base` (exclusive) up to HEAD —
    regardless of WHO committed it. `base=None` diffs from the empty tree (a
    brand-new repo's first capture)."""
    head = head_sha(repo_dir)
    if head is None or head == base:
        return ""
    return _git(repo_dir, "diff", base or EMPTY_TREE, head)
