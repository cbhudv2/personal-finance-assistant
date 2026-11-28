"""Container startup for Compose helpers: lock storage, migrate, then start the bot."""

import asyncio
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from app import main as application
from app.config import Settings
from app.deployment import DATA_CONTRACT, compatible
from app.logging_config import configure_logging


def database_path(settings: Settings) -> Path:
    database = make_url(settings.database_url).database
    if not database or database == ":memory:":
        raise ValueError("Container storage must be a persistent SQLite file")
    return Path(database).resolve()


@contextmanager
def runtime_lock(path: Path) -> Iterator[None]:
    with path.with_name(path.name + ".runtime.lock").open("a+b") as handle:
        if sys.platform == "win32":
            import msvcrt

            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            if sys.platform == "win32":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def prepare_database(settings: Settings) -> None:
    path = database_path(settings)
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_settings'"
            ).fetchone()
            if exists:
                row = connection.execute(
                    "SELECT value FROM app_settings WHERE key='deployment_data_contract'"
                ).fetchone()
                if row and row[0] != DATA_CONTRACT:
                    raise ValueError("Stored data contract requires a compatible image")
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "migrations")
    )
    config.attributes["database_url"] = settings.database_url
    command.upgrade(config, "head")
    if not compatible(DATA_CONTRACT, settings.database_url):
        raise ValueError("Persisted data is incompatible with this image")
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "INSERT INTO app_settings (key, value) VALUES ('deployment_data_contract', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (DATA_CONTRACT,),
        )


async def run(settings: Settings) -> None:
    with runtime_lock(database_path(settings)):
        await asyncio.to_thread(prepare_database, settings)
        await application.run(settings)


def main() -> int:
    configure_logging()
    try:
        settings = Settings()
        configure_logging(settings.log_level)
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        return 0
    except Exception:
        print(
            "Container startup failed; check configuration, storage, "
            "migrations and data compatibility."
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
