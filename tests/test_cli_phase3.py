"""edit-guard (strict mode) + sync-md + remember's on-write export."""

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
from brain_core.store import add_ticket, create_project
from brain_core.workspace import detect_name

runner = CliRunner()


@pytest.fixture()
def repo(tmp_path):
    d = tmp_path / "repo"
    d.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
    return d


@pytest.fixture()
def memory(monkeypatch):
    m = MemoryStore(DeterministicEmbeddings())
    monkeypatch.setattr(cli, "MEMORY", m)
    return m


def _payload(repo) -> str:
    return json.dumps({"cwd": str(repo)})


def test_edit_guard_off_by_default(session, repo):
    pid = slugify(detect_name(str(repo)))
    create_project(session, pid, "P")  # tracked repo, NO ticket
    res = runner.invoke(app, ["edit-guard"], input=_payload(repo))
    assert res.exit_code == 0  # NFR6: strict is opt-in


def test_edit_guard_strict_denies_without_ticket(session, repo, monkeypatch):
    monkeypatch.setenv("BRAIN_STRICT", "1")
    pid = slugify(detect_name(str(repo)))
    create_project(session, pid, "P")
    res = runner.invoke(app, ["edit-guard"], input=_payload(repo))
    assert res.exit_code == 2  # Claude deny

    codex = runner.invoke(app, ["edit-guard", "--engine", "codex"], input=_payload(repo))
    assert codex.exit_code == 0
    decision = json.loads(codex.output.strip().splitlines()[-1])
    assert decision["permissionDecision"] == "deny"


def test_edit_guard_strict_allows_with_ticket(session, repo, monkeypatch):
    monkeypatch.setenv("BRAIN_STRICT", "1")
    pid = slugify(detect_name(str(repo)))
    create_project(session, pid, "P")
    subprocess.run(["git", "-C", str(repo), "switch", "-q", "-c", "feature/x"], check=True)
    add_ticket(session, pid, "T", branch="feature/x")
    res = runner.invoke(app, ["edit-guard"], input=_payload(repo))
    assert res.exit_code == 0


def test_edit_guard_untracked_repo_never_denies(session, repo, monkeypatch):
    monkeypatch.setenv("BRAIN_STRICT", "1")
    res = runner.invoke(app, ["edit-guard"], input=_payload(repo))
    assert res.exit_code == 0


def test_remember_exports_md_on_write(session, memory, tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIN_WIKI_ROOT", str(tmp_path))
    create_project(session, "p", "P")
    out = remember(session, memory, "p", "Exported decision body.")
    assert out["exported"] is not None and out["exported"].endswith(".md")
    assert "Exported decision body." in open(out["exported"], encoding="utf-8").read()


def test_remember_without_wiki_root_skips_export(session, memory, monkeypatch):
    monkeypatch.delenv("BRAIN_WIKI_ROOT", raising=False)
    create_project(session, "p", "P")
    assert remember(session, memory, "p", "no vault configured")["exported"] is None


def test_sync_md_bulk_export(session, memory, tmp_path, monkeypatch):
    monkeypatch.delenv("BRAIN_WIKI_ROOT", raising=False)
    create_project(session, "p", "P")
    remember(session, memory, "p", "first decision")
    remember(session, memory, "p", "second decision", kind="note")
    monkeypatch.setenv("BRAIN_WIKI_ROOT", str(tmp_path))  # vault appears later
    res = runner.invoke(app, ["sync-md", "--project", "p"])
    assert res.exit_code == 0 and "exported 2 file(s)" in res.output
