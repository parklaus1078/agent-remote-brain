"""brain — record-commit / check-sync / snapshot / recall.

Hook IO contract: every command reads the engine's hook payload as JSON on
stdin (Claude and Codex both deliver payloads that way) and NEVER traps the
user (NFR6): BRAIN_ENFORCE=0 disables blocking, and any internal error
fails OPEN (pass with a stderr warning), because a broken brain must not
freeze the agent.

Engine adapter (strategy): the block DECISION is engine-neutral; only the
emission differs — Claude Stop blocks via exit code 2 + stderr, Codex Stop
via structured JSON on stdout (provisional schema pending the capability
probe; see impl plan §6 A5).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import typer

from brain_core import git as g
from brain_core.db import SessionLocal, init_db
from brain_core.diff_ingest import apply_diff, parse_diff
from brain_core.knowledge import recall as recall_hits
from brain_core.memory import MEMORY
from brain_core.models import Node
from brain_core.store import add_task, add_ticket, resolve_ticket, set_task_status
from brain_core.workspace import find_project

app = typer.Typer(add_completion=False, help="Deterministic hook commands for the agent brain.")

_SNAPSHOT = "brain-turn.json"  # lives in .git/ — per-checkout, never committed


def _payload() -> dict:
    if sys.stdin.isatty():
        return {}
    try:
        return json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return {}


def _cwd(payload: dict) -> str:
    return payload.get("cwd") or os.getcwd()


def _command_of(payload: dict) -> str:
    """The shell command a Bash-ish tool ran, wherever the engine put it."""
    tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
    return str(tool_input.get("command") or payload.get("command") or "")


def _git_dir(cwd: str) -> Path | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--git-dir"], cwd=cwd,
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    return (Path(cwd) / out).resolve()


def _dirty_hash(cwd: str) -> str:
    porcelain = subprocess.run(
        ["git", "status", "--porcelain"], cwd=cwd,
        capture_output=True, text=True, check=True,
    ).stdout
    return hashlib.sha256(porcelain.encode()).hexdigest()


def _commit_subject(cwd: str, sha: str) -> str:
    return subprocess.run(
        ["git", "log", "-1", "--format=%s", sha], cwd=cwd,
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _shas_between(cwd: str, base: str | None, head: str) -> list[str]:
    span = f"{base}..{head}" if base else head
    out = subprocess.run(
        ["git", "rev-list", span], cwd=cwd, capture_output=True, text=True, check=True,
    ).stdout.split()
    return out


def _recorded_shas(db, project_id: str) -> set[str]:
    tasks = db.query(Node).filter(
        Node.project_id == project_id, Node.kind == "task"
    ).all()
    return {(t.data or {}).get("commit") for t in tasks} - {None}


def _record_one(db, cwd: str, pid: str, ticket: Node, sha: str) -> None:
    """Record ONE commit as a task: active in_progress task wins (the 1-task=
    1-commit convention's hint), else a new task titled by the commit subject.
    Diff → code/test nodes + links; per-file patches stored for review."""
    children = db.query(Node).filter(
        Node.project_id == pid, Node.kind == "task",
        Node.id.startswith(f"{ticket.id}-s"),
    ).all()
    active = next((t for t in children if t.status == "in_progress"), None)
    task_id = active.id if active else add_task(
        db, pid, ticket.id, title=_commit_subject(cwd, sha) or sha[:8]
    )
    diff_text = g.diff_of_commit(cwd, sha)
    apply_diff(db, pid, task_id, sha, diff_text)
    task = db.get(Node, task_id)
    task.data = {
        **(task.data or {}),
        "commit": sha,
        "diff": [{"path": f.path, "patch": f.patch} for f in parse_diff(diff_text)],
    }
    db.commit()
    set_task_status(db, pid, task_id, "done")
    ticket.data = {**(ticket.data or {}), "last_sha": sha}
    db.commit()
    # stdout is model-visible context on PostToolUse — a one-liner helps
    print(f"[brain] recorded {task_id} ← commit {sha[:8]} (done)")


# ──────────────────────────────────────────────────────────────────────────────
@app.command("record-commit")
def record_commit() -> None:
    """PostToolUse(git commit): map the commit to a task, ingest its diff,
    link code/tests, mark done. Idempotent per commit sha."""
    try:
        payload = _payload()
        if "git commit" not in _command_of(payload):
            raise typer.Exit(0)  # not a commit — nothing to record
        cwd = _cwd(payload)
        head = g.head_sha(cwd) if _git_dir(cwd) else None
        if head is None:
            raise typer.Exit(0)

        init_db()
        db = SessionLocal()
        try:
            project = find_project(db, cwd)
            if project is None:
                raise typer.Exit(0)  # repo not tracked by the brain — stay out of the way
            pid = project.project_id
            if head in _recorded_shas(db, pid):
                raise typer.Exit(0)  # hook fired twice for the same commit

            branch = g.current_branch(cwd)
            ticket = resolve_ticket(db, pid, branch)
            if ticket is None and branch not in (None, "main", "master"):
                # branch IS the ticket — de-ceremony: auto-create instead of
                # making the human pre-declare it (only main/detached stays
                # a deliberate no-ticket zone).
                tid = add_ticket(db, pid, title=branch, branch=branch)
                ticket = db.get(Node, tid) if tid else None
                if ticket is not None:
                    print(f"[brain] created ticket {tid} from branch '{branch}'")
            if ticket is None:
                # visible warning + flag so check-sync can block the turn (A3)
                pending = list((project.data or {}).get("pending_commits", []))
                project.data = {**(project.data or {}), "pending_commits": [*pending, head]}
                db.commit()
                print(
                    f"[brain] commit {head[:8]} has no ticket (main/detached) — "
                    "set_active_ticket or create_ticket, then it will be recorded",
                    file=sys.stderr,
                )
                raise typer.Exit(0)

            recorded = _recorded_shas(db, pid)
            # sweep: commits that were pending (no ticket at the time) are
            # recoverable now that a ticket resolves — record them too
            pending = [
                s for s in (project.data or {}).get("pending_commits", [])
                if s not in recorded
            ]
            for sha in [*pending, head]:
                _record_one(db, cwd, pid, ticket, sha)
            if pending:
                project.data = {**(project.data or {}), "pending_commits": []}
                db.commit()
        finally:
            db.close()
    except typer.Exit:
        raise
    except Exception as e:  # noqa: BLE001 — recording must never break the agent's turn
        print(f"[brain] record-commit failed open: {e}", file=sys.stderr)
        raise typer.Exit(0) from e


# ──────────────────────────────────────────────────────────────────────────────
@app.command()
def snapshot() -> None:
    """UserPromptSubmit: save the turn-start repo state (HEAD + dirty hash) so
    check-sync judges only THIS turn's delta (no false positives from a repo
    that was already dirty)."""
    try:
        payload = _payload()
        cwd = _cwd(payload)
        git_dir = _git_dir(cwd)
        if git_dir is None:
            raise typer.Exit(0)
        state = {"head": g.head_sha(cwd), "dirty": _dirty_hash(cwd)}
        (git_dir / _SNAPSHOT).write_text(json.dumps(state), encoding="utf-8")
    except typer.Exit:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"[brain] snapshot failed open: {e}", file=sys.stderr)
    raise typer.Exit(0)


# ──────────────────────────────────────────────────────────────────────────────
def _block(engine: str, reason: str) -> None:
    if engine == "codex":
        # Provisional force-continue schema (capability probe pending — A5).
        print(json.dumps({"decision": "block", "reason": reason}))
        raise typer.Exit(0)
    print(reason, file=sys.stderr)
    raise typer.Exit(2)  # Claude: exit 2 blocks the stop and shows stderr


@app.command("check-sync")
def check_sync(
    engine: str = typer.Option("claude", help="claude|codex — block emission format"),
) -> None:
    """Stop: block the turn when this turn's work (commits or edits) has no
    corresponding task. Detection-grade (A1), fail-open (NFR6)."""
    try:
        if os.getenv("BRAIN_ENFORCE", "1") == "0":
            raise typer.Exit(0)  # escape hatch
        payload = _payload()
        cwd = _cwd(payload)
        git_dir = _git_dir(cwd)
        if git_dir is None:
            raise typer.Exit(0)

        init_db()
        db = SessionLocal()
        try:
            project = find_project(db, cwd)
            if project is None:
                raise typer.Exit(0)  # untracked repo — never trap the user here
            pid = project.project_id

            pending = (project.data or {}).get("pending_commits", [])
            if pending:
                _block(
                    engine,
                    f"[brain] {len(pending)} commit(s) unrecorded (no ticket): "
                    f"{', '.join(s[:8] for s in pending)}. "
                    "set_active_ticket (or create_ticket with this branch), then re-commit "
                    "or record them before ending the turn.",
                )

            snap_file = git_dir / _SNAPSHOT
            if not snap_file.exists():
                raise typer.Exit(0)  # no turn-start snapshot — can't judge, fail open
            snap = json.loads(snap_file.read_text(encoding="utf-8"))

            head = g.head_sha(cwd)
            if head and head != snap.get("head"):
                shas = _shas_between(cwd, snap.get("head"), head)
                unrecorded = [s for s in shas if s not in _recorded_shas(db, pid)]
                if unrecorded:
                    _block(
                        engine,
                        f"[brain] commit(s) this turn not mapped to any task: "
                        f"{', '.join(s[:8] for s in unrecorded)}. The record-commit hook "
                        "should have caught these — record them (add_task + link) first.",
                    )

            if _dirty_hash(cwd) != snap.get("dirty") and head == snap.get("head"):
                # edits this turn, uncommitted: fine IF a task is tracking the work
                ticket = resolve_ticket(db, pid, g.current_branch(cwd))
                tracking = []
                if ticket is not None:
                    tracking = db.query(Node).filter(
                        Node.project_id == pid, Node.kind == "task",
                        Node.id.startswith(f"{ticket.id}-s"),
                        Node.status.in_(("in_progress", "review")),
                    ).all()
                if not tracking:
                    _block(
                        engine,
                        "[brain] this turn edited files but no task tracks the work. "
                        "add_task (+ set_task_status in_progress) on the active ticket, "
                        "or commit so the work is recorded, before ending the turn.",
                    )
        finally:
            db.close()
    except typer.Exit:
        raise
    except Exception as e:  # noqa: BLE001 — a broken brain must never freeze the agent
        print(f"[brain] check-sync failed open: {e}", file=sys.stderr)
        raise typer.Exit(0) from e
    raise typer.Exit(0)


# ──────────────────────────────────────────────────────────────────────────────
@app.command("session-context")
def session_context() -> None:
    """SessionStart: print the boot context (project, active ticket, open
    tasks, recent decisions) — stdout becomes model-visible context on both
    engines (FR7)."""
    try:
        payload = _payload()
        cwd = _cwd(payload)
        if _git_dir(cwd) is None:
            raise typer.Exit(0)
        init_db()
        db = SessionLocal()
        try:
            project = find_project(db, cwd)
            if project is None:
                raise typer.Exit(0)  # untracked repo — inject nothing
            pid = project.project_id
            branch = g.current_branch(cwd)
            ticket = resolve_ticket(db, pid, branch)

            lines = [f"## Project brain: {project.title} ({pid})"]
            if ticket is not None:
                lines.append(f"- active ticket: {ticket.id} — {ticket.title} [{ticket.status}]")
                open_tasks = db.query(Node).filter(
                    Node.project_id == pid, Node.kind == "task",
                    Node.id.startswith(f"{ticket.id}-s"),
                    Node.status.in_(("backlog", "in_progress", "review", "blocked")),
                ).all()
                for t in sorted(open_tasks, key=lambda t: t.ordering or 0.0):
                    lines.append(f"  - {t.id} [{t.status}] {t.title}")
            elif branch in (None, "main", "master"):
                lines.append("- no active ticket (main/detached) — create_ticket or "
                             "set_active_ticket before code work")
            decisions = db.query(Node).filter(
                Node.project_id == pid, Node.kind == "decision"
            ).order_by(Node.created_at.desc()).limit(3).all()
            if decisions:
                lines.append("- recent decisions:")
                lines.extend(f"  - ({d.id}) {d.title}" for d in decisions)
            print("\n".join(lines))
        finally:
            db.close()
    except typer.Exit:
        raise
    except Exception as e:  # noqa: BLE001 — boot injection must never break a session
        print(f"[brain] session-context failed open: {e}", file=sys.stderr)
        raise typer.Exit(0) from e


def _print_hits(hits: list[dict]) -> None:
    if not hits:
        return
    print("## Relevant prior knowledge (brain recall)")
    for h in hits:
        tag = h["metadata"].get("node_id") or h["metadata"].get("wiki_path") or ""
        print(f"- ({tag}) {h['text'][:280]}")


# ──────────────────────────────────────────────────────────────────────────────
@app.command()
def recall(
    query: str,
    project: str | None = typer.Option(None),
    k: int = typer.Option(5),
) -> None:
    """Semantic recall over remembered knowledge (manual/scripted use)."""
    init_db()
    db = SessionLocal()
    try:
        hits = recall_hits(db, MEMORY, query, project_id=project, k=k)
    finally:
        db.close()
    _print_hits(hits)


@app.command("recall-hook")
def recall_hook(k: int = typer.Option(3)) -> None:
    """UserPromptSubmit: recall against the submitted prompt and print top-k —
    stdout is injected as model-visible context on both engines (FR6)."""
    try:
        payload = _payload()
        query = str(payload.get("prompt") or payload.get("user_prompt") or "").strip()
        if not query:
            raise typer.Exit(0)
        cwd = _cwd(payload)
        init_db()
        db = SessionLocal()
        try:
            project = find_project(db, cwd)
            pid = project.project_id if project else None
            _print_hits(recall_hits(db, MEMORY, query, project_id=pid, k=k))
        finally:
            db.close()
    except typer.Exit:
        raise
    except Exception as e:  # noqa: BLE001 — injection must never break a turn
        print(f"[brain] recall-hook failed open: {e}", file=sys.stderr)
        raise typer.Exit(0) from e


# ──────────────────────────────────────────────────────────────────────────────
@app.command("sync-md")
def sync_md(project: str = typer.Option(..., help="project id to export")) -> None:
    """Bulk re-export a project's knowledge nodes to the markdown vault
    (one-way mirror; the remember path already exports on write). No-op
    unless BRAIN_WIKI_ROOT is set."""
    from brain_core.promotion import promote_node

    init_db()
    db = SessionLocal()
    try:
        nodes = db.query(Node).filter(
            Node.project_id == project, Node.kind.in_(("decision", "note"))
        ).all()
        written = [p for n in nodes if (p := promote_node(n, MEMORY, index=False))]
    finally:
        db.close()
    print(f"[brain] exported {len(written)} file(s)")


# ──────────────────────────────────────────────────────────────────────────────
@app.command("edit-guard")
def edit_guard(
    engine: str = typer.Option("claude", help="claude|codex — deny emission format"),
) -> None:
    """PreToolUse(Edit/Write | apply_patch), STRICT MODE ONLY (BRAIN_STRICT=1):
    deny edits when no ticket resolves for the checkout. Default OFF — the
    escape hatch stays open (NFR6)."""
    try:
        if os.getenv("BRAIN_STRICT", "0") != "1":
            raise typer.Exit(0)  # strict mode not enabled — allow everything
        payload = _payload()
        cwd = _cwd(payload)
        if _git_dir(cwd) is None:
            raise typer.Exit(0)
        init_db()
        db = SessionLocal()
        try:
            project = find_project(db, cwd)
            if project is None:
                raise typer.Exit(0)  # untracked repo — never guard here
            if resolve_ticket(db, project.project_id, g.current_branch(cwd)) is not None:
                raise typer.Exit(0)
        finally:
            db.close()
        reason = ("[brain] strict mode: no ticket for this checkout — "
                  "create_ticket (branch) or set_active_ticket before editing.")
        if engine == "codex":
            print(json.dumps({"permissionDecision": "deny", "reason": reason}))
            raise typer.Exit(0)
        print(reason, file=sys.stderr)
        raise typer.Exit(2)  # Claude PreToolUse: exit 2 denies the tool call
    except typer.Exit:
        raise
    except Exception as e:  # noqa: BLE001 — a broken guard must never lock editing
        print(f"[brain] edit-guard failed open: {e}", file=sys.stderr)
        raise typer.Exit(0) from e


if __name__ == "__main__":
    app()
