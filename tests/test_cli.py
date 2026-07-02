"""brain CLI — record-commit idempotency/mapping and the check-sync truth table.

The CLI opens its own SessionLocal on the SAME shared in-memory engine as the
test fixture (StaticPool), so assertions read what the CLI wrote.
"""

from __future__ import annotations

import json
import subprocess

import pytest
from typer.testing import CliRunner

from brain_cli.main import app
from brain_core.ids import slugify
from brain_core.models import Node
from brain_core.store import add_task, add_ticket, create_project, set_task_status
from brain_core.workspace import detect_name

runner = CliRunner()


@pytest.fixture()
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(tmp_path), "config", k, v], check=True)
    return tmp_path


def _commit(repo, name: str, content: str, msg: str) -> str:
    (repo / name).write_text(content)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", msg], check=True)
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _payload(repo, command="git commit -m x") -> str:
    return json.dumps({"cwd": str(repo), "tool_input": {"command": command}})


def _project_for(session, repo) -> str:
    slug = slugify(detect_name(str(repo)))
    create_project(session, slug, "Test")
    return slug


def _branch(repo, name):
    subprocess.run(["git", "-C", str(repo), "switch", "-q", "-c", name], check=True)


# ── record-commit ─────────────────────────────────────────────────────────────

def test_record_commit_maps_commit_to_task(session, repo):
    pid = _project_for(session, repo)
    _branch(repo, "feature/x")
    add_ticket(session, pid, "Feature", branch="feature/x")
    sha = _commit(repo, "impl.py", "x = 1\n", "add impl")

    res = runner.invoke(app, ["record-commit"], input=_payload(repo))
    assert res.exit_code == 0 and "recorded" in res.output

    task = session.query(Node).filter(Node.kind == "task").one()
    assert task.title == "add impl" and task.status == "done"
    assert task.data["commit"] == sha
    assert task.data["diff"][0]["path"] == "impl.py"
    assert session.get(Node, "cr:impl.py") is not None  # diff ingested


def test_record_commit_idempotent(session, repo):
    pid = _project_for(session, repo)
    _branch(repo, "feature/x")
    add_ticket(session, pid, "Feature", branch="feature/x")
    _commit(repo, "impl.py", "x = 1\n", "add impl")
    runner.invoke(app, ["record-commit"], input=_payload(repo))
    runner.invoke(app, ["record-commit"], input=_payload(repo))  # hook fired twice
    assert session.query(Node).filter(Node.kind == "task").count() == 1


def test_record_commit_prefers_active_in_progress_task(session, repo):
    pid = _project_for(session, repo)
    _branch(repo, "feature/x")
    tid = add_ticket(session, pid, "Feature", branch="feature/x")
    task = add_task(session, pid, tid, "planned work")
    set_task_status(session, pid, task, "in_progress")
    _commit(repo, "impl.py", "x = 1\n", "does not matter")

    runner.invoke(app, ["record-commit"], input=_payload(repo))
    session.expire_all()
    assert session.get(Node, task).status == "done"  # mapped to the hinted task
    assert session.query(Node).filter(Node.kind == "task").count() == 1


def test_record_commit_without_ticket_flags_pending(session, repo):
    pid = _project_for(session, repo)  # committing on main, no ticket
    _commit(repo, "impl.py", "x = 1\n", "orphan commit")
    res = runner.invoke(app, ["record-commit"], input=_payload(repo))
    assert res.exit_code == 0
    session.expire_all()
    project = session.get(Node, pid)
    assert len(project.data["pending_commits"]) == 1
    assert session.query(Node).filter(Node.kind == "task").count() == 0
    # main must NOT spawn an auto-ticket (deliberate no-ticket zone)
    assert session.query(Node).filter(Node.kind == "ticket").count() == 0


def test_record_commit_feature_branch_autocreates_ticket(session, repo):
    """De-ceremony: a feature branch with no pre-declared ticket gets one
    created from the branch name — commit → recorded, zero human steps."""
    _project_for(session, repo)
    _branch(repo, "feature/auto")  # no create_ticket beforehand
    sha = _commit(repo, "impl.py", "x = 1\n", "work on auto branch")

    res = runner.invoke(app, ["record-commit"], input=_payload(repo))
    assert res.exit_code == 0
    assert "created ticket" in res.output and "feature/auto" in res.output

    session.expire_all()
    ticket = session.query(Node).filter(Node.kind == "ticket").one()
    assert ticket.title == "feature/auto"
    assert ticket.data["branch"] == "feature/auto"
    task = session.query(Node).filter(Node.kind == "task").one()
    assert task.data["commit"] == sha and task.status == "done"


def test_record_commit_sweeps_pending_once_ticket_exists(session, repo):
    pid = _project_for(session, repo)
    _commit(repo, "a.py", "a = 1\n", "orphan one")
    runner.invoke(app, ["record-commit"], input=_payload(repo))  # -> pending

    _branch(repo, "feature/x")
    add_ticket(session, pid, "Feature", branch="feature/x")
    _commit(repo, "b.py", "b = 2\n", "real work")
    runner.invoke(app, ["record-commit"], input=_payload(repo))

    session.expire_all()
    assert session.query(Node).filter(Node.kind == "task").count() == 2  # swept + new
    assert session.get(Node, pid).data["pending_commits"] == []


def test_record_commit_ignores_non_commit_and_untracked(session, repo):
    res = runner.invoke(app, ["record-commit"], input=_payload(repo, command="ls -la"))
    assert res.exit_code == 0
    # tracked command but the repo has no project row -> stays out of the way
    _commit(repo, "impl.py", "x = 1\n", "add impl")
    res = runner.invoke(app, ["record-commit"], input=_payload(repo))
    assert res.exit_code == 0
    assert session.query(Node).count() == 0


# ── snapshot + check-sync truth table ────────────────────────────────────────

def _snap(repo):
    assert runner.invoke(app, ["snapshot"], input=_payload(repo, command="")).exit_code == 0


def _check(repo, engine="claude"):
    return runner.invoke(app, ["check-sync", "--engine", engine], input=_payload(repo, command=""))


def test_check_sync_passes_clean_turn(session, repo):
    _project_for(session, repo)
    _commit(repo, "seed.py", "s = 0\n", "seed")
    _snap(repo)
    assert _check(repo).exit_code == 0  # no edits, no commits -> pass


def test_check_sync_blocks_unrecorded_commit(session, repo):
    _project_for(session, repo)
    _commit(repo, "seed.py", "s = 0\n", "seed")
    _snap(repo)
    _commit(repo, "sneaky.py", "s = 1\n", "bypassed the hook")  # no record-commit ran
    res = _check(repo)
    assert res.exit_code == 2  # Claude block


def test_check_sync_blocks_untracked_edits(session, repo):
    _project_for(session, repo)
    _commit(repo, "seed.py", "s = 0\n", "seed")
    _snap(repo)
    (repo / "wip.py").write_text("w = 1\n")  # edits, no task tracks them
    res = _check(repo)
    assert res.exit_code == 2


def test_check_sync_passes_edits_with_tracking_task(session, repo):
    pid = _project_for(session, repo)
    _branch(repo, "feature/x")
    tid = add_ticket(session, pid, "Feature", branch="feature/x")
    task = add_task(session, pid, tid, "wip work")
    set_task_status(session, pid, task, "in_progress")
    _commit(repo, "seed.py", "s = 0\n", "seed")
    _snap(repo)
    (repo / "wip.py").write_text("w = 1\n")
    assert _check(repo).exit_code == 0  # an in_progress task tracks the work


def test_check_sync_pre_dirty_repo_not_blamed(session, repo):
    _project_for(session, repo)
    _commit(repo, "seed.py", "s = 0\n", "seed")
    (repo / "already.py").write_text("pre-existing dirt\n")
    _snap(repo)  # snapshot taken while ALREADY dirty
    assert _check(repo).exit_code == 0  # no NEW delta this turn


def test_check_sync_codex_emits_block_json_not_exit2(session, repo):
    _project_for(session, repo)
    _commit(repo, "seed.py", "s = 0\n", "seed")
    _snap(repo)
    _commit(repo, "sneaky.py", "s = 1\n", "bypassed")
    res = _check(repo, engine="codex")
    assert res.exit_code == 0  # Codex signals via JSON, not exit code
    decision = json.loads(res.output.strip().splitlines()[-1])
    assert decision["decision"] == "block" and "not mapped" in decision["reason"]


def test_check_sync_escape_hatch(session, repo, monkeypatch):
    _project_for(session, repo)
    _commit(repo, "seed.py", "s = 0\n", "seed")
    _snap(repo)
    _commit(repo, "sneaky.py", "s = 1\n", "bypassed")
    monkeypatch.setenv("BRAIN_ENFORCE", "0")
    assert _check(repo).exit_code == 0  # NFR6: never trap the user


def test_check_sync_untracked_repo_never_blocks(session, repo):
    _commit(repo, "seed.py", "s = 0\n", "seed")
    _snap(repo)
    (repo / "wip.py").write_text("w = 1\n")
    assert _check(repo).exit_code == 0  # no project row -> stay out of the way
