"""DuckDB connection settings shared by every module."""

from __future__ import annotations

import os
from pathlib import Path

import duckdb

MEMORY_LIMIT = os.environ.get("TRACEWISE_MEMORY_LIMIT", "2GB")
THREADS = int(os.environ.get("TRACEWISE_THREADS", "3"))


def default_db() -> Path:
    """The database to use: $TRACEWISE_DB, else the full log if it was loaded, else the bundled sample."""
    if env := os.environ.get("TRACEWISE_DB"):
        return Path(env)
    full = Path("data/full/tracewise.duckdb")
    return full if full.exists() else Path("data/sample/tracewise.duckdb")


def connect(path: Path | str | None, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(":memory:" if path is None else str(path), read_only=read_only)
    try:
        con.execute(f"SET memory_limit = '{MEMORY_LIMIT}'")
        con.execute(f"SET threads = {THREADS}")
    except duckdb.InvalidInputException:
        # DuckDB shares one database instance per file within a process; an earlier read-only tool
        # connection (tools.open_readonly) has already applied these settings and locked them.
        pass
    return con
