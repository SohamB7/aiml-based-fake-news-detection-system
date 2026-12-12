"""Database access: SQLite by default, PostgreSQL via DATABASE_URL."""

import sqlite3
from pathlib import Path
from typing import Any, Optional

# Integrity errors from either driver (duplicate email handling).
INTEGRITY_ERRORS: tuple = (sqlite3.IntegrityError,)
try:  # optional dependency
    import psycopg as _psycopg

    INTEGRITY_ERRORS = INTEGRITY_ERRORS + (_psycopg.IntegrityError,)
except ImportError:  # pragma: no cover - depends on environment
    _psycopg = None


def is_postgres_url(target: str) -> bool:
    return str(target).startswith(("postgres://", "postgresql://"))


def validate_database_url(url: Optional[str]) -> Optional[str]:
    """Return a clear error for an unsupported DATABASE_URL, else None."""
    if not url:
        return None
    if is_postgres_url(url):
        return None
    return (
        "DATABASE_URL must start with postgres:// or postgresql:// "
        "(leave it unset to use the default SQLite database)."
    )


def translate_placeholders(sql: str) -> str:
    """SQLite "?" placeholders -> PostgreSQL "%s" placeholders."""
    return sql.replace("?", "%s")


class _Cursor:
    """Small cursor wrapper exposing lastrowid/rowcount/fetch*."""

    def __init__(self, raw: Any, lastrowid: Optional[int] = None):
        self._raw = raw
        self.lastrowid = lastrowid
        if self.lastrowid is None:
            self.lastrowid = getattr(raw, "lastrowid", None)
        self.rowcount = raw.rowcount

    def fetchone(self):
        return self._raw.fetchone()

    def fetchall(self):
        return self._raw.fetchall()


class _Connection:
    """Context-manager connection for either driver."""

    def __init__(self, raw: Any, postgres: bool):
        self._raw = raw
        self.postgres = postgres

    def __enter__(self) -> "_Connection":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            if exc_type is None:
                self._raw.commit()
            else:
                self._raw.rollback()
        finally:
            self._raw.close()
        return False

    def execute(self, sql: str, params: tuple = ()) -> _Cursor:
        if not self.postgres:
            return _Cursor(self._raw.execute(sql, params))
        statement = translate_placeholders(sql)
        wants_id = (
            statement.lstrip().upper().startswith("INSERT")
            and "RETURNING" not in statement.upper()
        )
        if wants_id:
            statement = statement.rstrip().rstrip(";") + " RETURNING id"
        raw = self._raw.execute(statement, params)
        lastrowid = None
        if wants_id:
            row = raw.fetchone()
            lastrowid = int(row["id"]) if row else None
        return _Cursor(raw, lastrowid=lastrowid)


def connect(target: str) -> _Connection:
    """Open a connection to a SQLite path or a PostgreSQL URL."""
    if is_postgres_url(target):
        if _psycopg is None:
            raise RuntimeError(
                "DATABASE_URL is set to a PostgreSQL URL but psycopg is "
                "not installed. Run: pip install -r "
                "requirements-optional.txt (or unset DATABASE_URL to "
                "use the default SQLite database)."
            )
        from psycopg.rows import dict_row

        raw = _psycopg.connect(target, row_factory=dict_row)
        return _Connection(raw, postgres=True)
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(path)
    raw.row_factory = sqlite3.Row
    return _Connection(raw, postgres=False)
