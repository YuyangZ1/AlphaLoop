"""
SQLAlchemy engine construction from environment.

Connection string resolution order:
    1. DATABASE_URL   (e.g. postgresql+psycopg2://user:pass@host:5432/db)
    2. POSTGRES_* parts, assembled into a URL.
    3. A localhost default (matches docker-compose.yml).

The engine is created once and cached, with a bounded connection pool so
the Flask service can serve concurrent requests without exhausting Postgres
connections.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

ROOT = Path(__file__).resolve().parent.parent


def _database_url() -> str:
    load_dotenv(ROOT / ".env")
    url = os.getenv("DATABASE_URL")
    if url:
        return url
    user = os.getenv("POSTGRES_USER", "quant")
    pw = os.getenv("POSTGRES_PASSWORD", "quant")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    db = os.getenv("POSTGRES_DB", "quant")
    return f"postgresql+psycopg2://{user}:{pw}@{host}:{port}/{db}"


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Return a process-wide pooled engine (created on first call)."""
    return create_engine(
        _database_url(),
        pool_size=5,
        max_overflow=5,
        pool_pre_ping=True,   # recycle dead connections transparently
        future=True,
    )
