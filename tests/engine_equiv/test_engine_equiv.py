"""Engine equivalence (FR10): the SAME brain commands driven by a Claude-shaped
payload and a Codex-shaped payload must produce the SAME graph and the SAME
block decision — only the emission format differs.

Normalization (impl plan §6): volatile fields are excluded before comparison —
created_at/updated_at and commit-sha-derived values (data.commit, last_sha,
diff). Git dates are pinned so runs are deterministic.
"""

from __future__ import annotations

import json
import subprocess

from typer.testing import CliRunner

from brain_cli.main import app
from brain_core.db import Base, SessionLocal, engine, init_db
from brain_core.ids import slugify
from brain_core.models import Edge, Node
from brain_core.store import add_ticket, create_project
from brain_core.workspace import detect_name

runner = CliRunner()

_VOLATILE_DATA_KEYS = {"commit", "last_sha", "diff", "pending_commits"}


def claude_payload(repo, command: str) -> str:
    return json.dumps({
        "hook_event_name": "PostToolUse", "cwd": str(repo),
        "tool_name": "Bash", "tool_input": {"command": command},
    })


def codex_payload(repo, command: str) -> str:
    # Codex delivers the same information with its own field spelling.
    return json.dumps({
        "event": "PostToolUse", "cwd": str(repo),
        "toolInput": {"command": command},
    })


def _normalized_snapshot(db) -> tuple:
    nodes = tuple(
        (n.id, n.project_id, n.kind, n.title, n.status, n.ordering,
         tuple(sorted(k for k in (n.data or {}) if k not in _VOLATILE_DATA_KEYS)))
        for n in sorted(db.query(Node).all(), key=lambda n: n.id)
    )
    edges = tuple(
        (e.id, e.src, e.dst, e.kind)
        for e in sorted(db.query(Edge).all(), key=lambda e: e.id)
    )
    return nodes, edges


def _make_repo(tmp_path, name: str):
    repo = tmp_path / name
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(repo), "config", k, v], check=True)
    return repo


def _commit(repo, name: str, content: str, msg: str) -> None:
    (repo / name).write_text(content)
    env = {
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00 +0000",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00 +0000",
    }
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", msg],
        check=True, env={**__import__("os").environ, **env},
    )


def _run_scenario(tmp_path, engine_name: str, payload_fn) -> tuple:
    """Fresh DB + fresh repo → ticket → commit → record hook → snapshot.
    Both runs use the SAME repo dir name (under different parents), so the
    detected project id is identical and snapshots compare directly."""
    Base.metadata.drop_all(engine)
    init_db(engine)
    repo = _make_repo(tmp_path / engine_name, "equiv-repo")
    db = SessionLocal()
    try:
        pid = slugify(detect_name(str(repo)))
        create_project(db, pid, "Equiv")
        subprocess.run(["git", "-C", str(repo), "switch", "-q", "-c", "feature/x"], check=True)
        add_ticket(db, pid, "Feature", branch="feature/x")
        _commit(repo, "impl.py", "x = 1\n", "add impl")
        (repo / "tests").mkdir()
        _commit(repo, "tests/test_impl.py", "def test(): pass\n", "add test")

        res = runner.invoke(
            app, ["record-commit"], input=payload_fn(repo, "git commit -m 'add test'")
        )
        assert res.exit_code == 0, res.output
        return _normalized_snapshot(db)
    finally:
        db.close()


def test_same_graph_from_claude_and_codex_payloads(tmp_path):
    claude_snap = _run_scenario(tmp_path, "claude-repo", claude_payload)
    codex_snap = _run_scenario(tmp_path, "codex-repo", codex_payload)
    assert claude_snap == codex_snap


def test_block_decision_identical_emission_differs(tmp_path, session):
    """check-sync: same verdict both engines; exit-2/stderr vs JSON only."""
    repo = _make_repo(tmp_path, "block-repo")
    pid = slugify(detect_name(str(repo)))
    create_project(session, pid, "Equiv")
    _commit(repo, "seed.py", "s = 0\n", "seed")
    stop_payload = json.dumps({"cwd": str(repo)})
    assert runner.invoke(app, ["snapshot"], input=stop_payload).exit_code == 0
    _commit(repo, "sneaky.py", "s = 1\n", "bypassed the hook")

    claude = runner.invoke(app, ["check-sync", "--engine", "claude"], input=stop_payload)
    codex = runner.invoke(app, ["check-sync", "--engine", "codex"], input=stop_payload)

    assert claude.exit_code == 2  # Claude blocks via exit code
    assert codex.exit_code == 0  # Codex blocks via structured JSON
    decision = json.loads(codex.output.strip().splitlines()[-1])
    assert decision["decision"] == "block"
    # the DECISION (reason) is engine-neutral — same detector, same message
    assert "not mapped to any task" in decision["reason"]


def test_pass_decision_identical(tmp_path, session):
    repo = _make_repo(tmp_path, "pass-repo")
    pid = slugify(detect_name(str(repo)))
    create_project(session, pid, "Equiv")
    _commit(repo, "seed.py", "s = 0\n", "seed")
    stop_payload = json.dumps({"cwd": str(repo)})
    assert runner.invoke(app, ["snapshot"], input=stop_payload).exit_code == 0

    for engine_name in ("claude", "codex"):
        res = runner.invoke(app, ["check-sync", "--engine", engine_name], input=stop_payload)
        assert res.exit_code == 0, engine_name
