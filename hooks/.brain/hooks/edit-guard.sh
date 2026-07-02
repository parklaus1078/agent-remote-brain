#!/bin/sh
# PreToolUse(Edit/Write | apply_patch) — STRICT mode only (BRAIN_STRICT=1):
# deny edits when no ticket resolves. Default off; register this hook only if
# you want ticket-first editing enforced. Pass --engine codex on Codex.
exec brain edit-guard --engine "${1:-claude}"
