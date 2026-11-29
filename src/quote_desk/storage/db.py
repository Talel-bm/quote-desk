"""Opening app.sqlite and applying migrations.

Migrations are numbered SQL files in `storage/migrations/` (001_*.sql, 002_*.sql, ...).
SQLite's `PRAGMA user_version` remembers the last one applied, so `connect()` applies
only the new ones. No migration framework is needed for this (ADR 5).
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Importing projections registers the projector functions that append() runs.
import quote_desk.storage.projections  # noqa: F401

MIGRATIONS = Path(__file__).parent / "migrations"


def migration_files() -> list[tuple[int, Path]]:
    """All migration files with their number, in order."""
    files = sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))
    return [(int(f.name[:3]), f) for f in files]


def migrate(conn: sqlite3.Connection) -> int:
    """Apply migrations newer than the database's user_version; return the new version."""
    files = migration_files()
    known = files[-1][0] if files else 0
    for number, path in files:
        # Take the write lock BEFORE reading the version, so two processes starting at
        # once cannot both apply the same migration (audit N3).
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        if current > known:
            conn.execute("ROLLBACK")
            raise RuntimeError(
                f"database is at migration {current}, newer than this code ({known})"
            )
        if number <= current:
            conn.execute("ROLLBACK")
            continue
        try:
            for statement in split_sql(path.read_text(encoding="utf-8")):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {number}")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def split_sql(script: str) -> list[str]:
    """Split a migration into statements (a trigger body's inner ';' stays with it)."""
    statements, buffer = [], ""
    for line in script.splitlines(keepends=True):
        if line.strip().startswith("--") and not buffer:
            continue
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    return [s for s in statements if s]


def connect(path: Path | str) -> sqlite3.Connection:
    """Open (or create) the app database, configured and fully migrated.

    `isolation_level=None` means Python never starts transactions on its own: we open
    them explicitly with `transaction()`, so we always know what is committed together.
    """
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer
    migrate(conn)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run a block as one transaction: all of it is saved, or none of it.

    BEGIN IMMEDIATE takes the write lock at the start, so two writers can never
    interleave inside a transaction.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
