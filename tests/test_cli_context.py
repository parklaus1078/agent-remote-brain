"""session-context / recall-hook — the model-visible injection paths (FR6/FR7)."""

from __future__ import annotations

import json
import subprocess

import pytest
from typer.testing import CliRunner

import brain_cli.main as cli
from brain_cli.main import app
from brain_core.embeddings import DeterministicEmbeddings
from brain_core.ids import slugify
from brain_core.knowledge import remember
from brain_core.memory import MemoryStore
from brain_core.store import add_task, add_ticket, create_project, set_task_status
from brain_core.workspace import detect_name

runner = CliRunner()


@pytest.fixture()
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(tmp_path), "config", k, v], check=True)
    return tmp_path


@pytest.fixture()
def memory(monkeypatch):
    """Pin the CLI's process-wide MEMORY to a fresh in-memory store per test."""
    m = MemoryStore(DeterministicEmbeddings())
    monkeypatch.setattr(cli, "MEMORY", m)
    return m


def _setup(session, repo):
    pid = slugify(detect_name(str(repo)))
    create_project(session, pid, "Ctx")
    subprocess.run(["git", "-C", str(repo), "switch", "-q", "-c", "feature/x"], check=True)
    tid = add_ticket(session, pid, "Feature work", branch="feature/x")
    return pid, tid


def test_session_context_injects_ticket_tasks_decisions(session, repo, memory):
    pid, tid = _setup(session, repo)
    task = add_task(session, pid, tid, "open work")
    set_task_status(session, pid, task, "in_progress")
    remember(session, memory, pid, "We picked SQLite for tests.")

    res = runner.invoke(app, ["session-context"], input=json.dumps({"cwd": str(repo)}))
    assert res.exit_code == 0
    assert f"active ticket: {tid}" in res.output
    assert f"{task} [in_progress] open work" in res.output
    assert "recent decisions:" in res.output and "We picked SQLite" in res.output


def test_session_context_untracked_repo_prints_nothing(session, repo):
    res = runner.invoke(app, ["session-context"], input=json.dumps({"cwd": str(repo)}))
    assert res.exit_code == 0 and res.output.strip() == ""


def test_session_context_main_without_ticket_nudges(session, repo):
    pid = slugify(detect_name(str(repo)))
    create_project(session, pid, "Ctx")
    res = runner.invoke(app, ["session-context"], input=json.dumps({"cwd": str(repo)}))
    assert "no active ticket" in res.output


def test_recall_hook_injects_topk_for_prompt(session, repo, memory):
    pid, _ = _setup(session, repo)
    remember(session, memory, pid, "Postgres is the single source of truth here.")
    payload = json.dumps({"cwd": str(repo), "prompt": "single source of truth?"})
    res = runner.invoke(app, ["recall-hook"], input=payload)
    assert res.exit_code == 0
    assert "Relevant prior knowledge" in res.output
    assert "single source of truth" in res.output


def test_recall_hook_empty_prompt_silent(session, repo):
    res = runner.invoke(app, ["recall-hook"], input=json.dumps({"cwd": str(repo)}))
    assert res.exit_code == 0 and res.output.strip() == ""
