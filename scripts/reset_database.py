"""Explicit administrative reset; not a bot command, AI tool or application startup task."""

import sqlite3
from contextlib import closing
from pathlib import Path

from app.database.models import Base
from app.entrypoint import runtime_lock


def reset_database(path: Path) -> None:
    if not path.is_file():
        raise ValueError("Existing finance database is required")
    expected = set(Base.metadata.tables) | {"alembic_version"}
    with (
        runtime_lock(path),
        closing(sqlite3.connect(path, isolation_level=None, timeout=5)) as connection,
    ):
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        try:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if not tables <= expected:
                raise ValueError("Unknown tables; refusing to reset unexpected database schema")
            for name in sorted(tables):
                # Names come from the application's fixed metadata allowlist, not user/AI input.
                connection.execute('DROP TABLE "' + name + '"')
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise


if __name__ == "__main__":
    try:
        reset_database(Path("/data/finance.db"))
    except Exception:
        print("Database reset failed; no schema-reset transaction was committed.")
        raise SystemExit(1) from None
    print("Application tables cleared. Startup will recreate an empty finance database.")
