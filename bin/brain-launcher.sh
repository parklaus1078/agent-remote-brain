#!/bin/sh
# agent-brain plugin launcher — the single entry point for bundled hooks and
# the bundled MCP server. Resolves the python env, loads user config, then
# dispatches. Hooks NEVER hard-fail through this (fail-open, NFR6).
#
# Usage:
#   brain-launcher.sh provision            # create the venv + install (setup)
#   brain-launcher.sh mcp                  # run the MCP server (stdio)
#   brain-launcher.sh <brain subcommand>   # e.g. record-commit, check-sync …
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$ROOT/.venv"
CFG="${XDG_CONFIG_HOME:-$HOME/.config}/agent-brain/env"

# ── user config (~/.config/agent-brain/env), shell env wins ─────────────────
_db="${DATABASE_URL:-}"; _emb="${BRAIN_EMBEDDINGS:-}"; _wiki="${BRAIN_WIKI_ROOT:-}"
_enf="${BRAIN_ENFORCE:-}"; _strict="${BRAIN_STRICT:-}"
if [ -f "$CFG" ]; then
  # shellcheck disable=SC1090
  . "$CFG"
fi
[ -n "$_db" ] && DATABASE_URL="$_db"
[ -n "$_emb" ] && BRAIN_EMBEDDINGS="$_emb"
[ -n "$_wiki" ] && BRAIN_WIKI_ROOT="$_wiki"
[ -n "$_enf" ] && BRAIN_ENFORCE="$_enf"
[ -n "$_strict" ] && BRAIN_STRICT="$_strict"
export DATABASE_URL BRAIN_EMBEDDINGS BRAIN_WIKI_ROOT BRAIN_ENFORCE BRAIN_STRICT 2>/dev/null

# ── provisioning ─────────────────────────────────────────────────────────────
provision() {
  if [ ! -x "$VENV/bin/python" ]; then
    echo "[agent-brain] creating venv at $VENV …" >&2
    python3 -m venv "$VENV" || exit 1
    # NON-editable on purpose: a plugin cache copy is an immutable snapshot,
    # and editable installs can hijack another checkout's import pointer.
    "$VENV/bin/pip" -q install "$ROOT[postgres]" || exit 1
  fi
  echo "[agent-brain] env ready: $("$VENV/bin/python" --version)" >&2
}

cmd="${1:-}"
[ $# -gt 0 ] && shift

case "$cmd" in
  provision)
    provision
    exit 0
    ;;
  mcp)
    if [ ! -x "$VENV/bin/python" ]; then
      # MCP clients time out fast — fail loud & clear instead of pip-installing
      # inside the handshake window.
      echo "[agent-brain] python env missing — run /agent-brain:setup first" >&2
      exit 1
    fi
    exec "$VENV/bin/python" -m mcp_server.server
    ;;
  "")
    echo "usage: brain-launcher.sh provision|mcp|<brain subcommand>" >&2
    exit 1
    ;;
  *)
    if [ ! -x "$VENV/bin/brain" ]; then
      # A hook fired before setup — stay out of the agent's way (fail open).
      echo "[agent-brain] not set up yet (run /agent-brain:setup) — hook skipped" >&2
      exit 0
    fi
    exec "$VENV/bin/brain" "$cmd" "$@"
    ;;
esac
