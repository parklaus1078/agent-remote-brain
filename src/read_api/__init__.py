"""read_api — the thin read-only FastAPI that feeds the web viewer.

No write surface at all. The ETag is DB-derived (max(nodes.updated_at) +
count per project), so writes from ANY process (mcp_server, brain_cli)
invalidate cached polls — the v3 in-process revision counter could not see
other writers (impl plan §2).
"""
