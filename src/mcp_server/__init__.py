"""mcp_server — the FastMCP tool surface the agent connects to.

Thin adapter: every tool wraps a brain_core function (no new business logic
here). Writes go to Postgres; knowledge writes reindex immediately (NFR2).
"""
