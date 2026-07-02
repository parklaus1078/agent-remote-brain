"""Environment configuration — the single place BRAIN_* / DATABASE_URL are read.

Explicit over implicit: every consumer imports from here instead of scattering
os.getenv calls. `.env` at the repo root is loaded once (never committed; see
.env.example).
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()  # no-op when no .env is present

# The single source-of-truth database. All writer/reader processes (mcp_server,
# brain_cli, read_api) must resolve the SAME url (NFR1).
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+pysqlite:///:memory:")

# pgvector collection shared by every process (NFR1).
MEMORY_COLLECTION = "brain_memory"


def embeddings_mode() -> str:
    """`huggingface` selects the real local model; anything else selects the
    deterministic offline embeddings. Read per-call so tests can flip it."""
    return os.getenv("BRAIN_EMBEDDINGS", "")


def wiki_root() -> str | None:
    """Root of the markdown export vault; None disables export (safe default —
    never write into a real vault unconfigured)."""
    return os.getenv("BRAIN_WIKI_ROOT") or None
