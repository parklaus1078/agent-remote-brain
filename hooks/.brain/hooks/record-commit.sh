#!/bin/sh
# PostToolUse(Bash) → record a git commit as a task. Thin launcher: ALL logic
# lives in the `brain` binary so this file stays byte-stable (Codex pins hook
# trust to the script hash). Payload passes through on stdin.
exec brain record-commit
