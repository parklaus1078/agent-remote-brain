"""Autogenerate comparison filters — importable WITHOUT an Alembic run.

env.py is an Alembic script (exec'd with context configured); anything a test
or tool needs to import lives here instead, so importing never executes
migration bootstrap.
"""

from __future__ import annotations

# Postgres-only artifacts created in migrations but not declared on the ORM —
# excluded so `alembic revision --autogenerate` stays empty after upgrade head.
PG_ONLY_INDEXES = {
    "ix_nodes_data_gin",
    "ix_nodes_content_fts",
    "ix_embedding_node_id",
    "ix_embedding_project",
}
# langchain-postgres owns its own tables (the pgvector collection).
FOREIGN_TABLES = {"langchain_pg_embedding", "langchain_pg_collection"}


def include_object(obj, name, type_, reflected, compare_to):  # noqa: ANN001
    if type_ == "index" and name in PG_ONLY_INDEXES:
        return False
    if type_ == "table" and name in FOREIGN_TABLES:
        return False
    return True
