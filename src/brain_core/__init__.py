"""brain_core — the FastAPI-independent data core of the MCP Agent Brain.

Owns the Postgres single source of truth (nodes/edges graph + text content +
pgvector embeddings) and exposes pure, Session-taking functions. Consumed by
`mcp_server`, `brain_cli`, and `read_api`; imports NONE of fastapi/langgraph/mcp
(boundary rule, impl plan §2).
"""
