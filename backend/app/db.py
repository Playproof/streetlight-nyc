from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import REPO_ROOT, get_settings

logger = logging.getLogger("streetlight.db")

_pool: ConnectionPool | None = None


def init_pool(database_url: str | None = None) -> ConnectionPool:
    global _pool
    if _pool is None:
        dsn = database_url or get_settings().database_url
        _pool = ConnectionPool(
            conninfo=dsn,
            min_size=1,
            max_size=12,
            max_idle=240,
            check=ConnectionPool.check_connection,
            kwargs={"row_factory": dict_row},
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_conn() -> Generator[psycopg.Connection, None, None]:
    pool = init_pool()
    with pool.connection() as conn:
        yield conn


def run_migrations(database_url: str | None = None) -> list[str]:
    dsn = database_url or get_settings().database_url
    migrations_dir = REPO_ROOT / "migrations"
    applied: list[str] = []
    sql_files = sorted(migrations_dir.glob("*.sql"))
    with psycopg.connect(dsn) as conn:
        for sql_file in sql_files:
            sql = sql_file.read_text(encoding="utf-8")
            with conn.cursor() as cur:
                cur.execute(sql)
            # Commit each migration file individually so later migrations may reference newly added enum values
            conn.commit()
            applied.append(sql_file.name)
    logger.info("Applied SQL migrations: %s", applied)
    return applied
