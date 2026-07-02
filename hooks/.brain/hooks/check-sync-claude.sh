#!/bin/sh
# Stop (Claude) → block the turn when work is unrecorded (exit 2 + stderr).
exec brain check-sync --engine claude
