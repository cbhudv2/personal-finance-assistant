"""Offline deployment preflight and conservative, read-only rollback compatibility."""

import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from sqlalchemy.engine import make_url

from app.config import Settings
from app.database.connection import migration_heads
from app.services.contracts import MutationBatch, OperationPreview
from app.services.scheduled import JobPayload, JobStatus, JobType

# Bump whenever persisted payload meaning or financial interpretation changes, even
# without a SQL migration. Older images must refuse rollback across that boundary.
DATA_CONTRACT = "finance-v1"


def compatible(contract: str, database_url: str) -> bool:
    if contract != DATA_CONTRACT:
        return False
    database = make_url(database_url).database
    if not database or database == ":memory:":
        return False
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
        connection.execute("PRAGMA query_only=ON")
        heads = {row[0] for row in connection.execute("SELECT version_num FROM alembic_version")}
        if heads != migration_heads():
            return False
        stored_contract = connection.execute(
            "SELECT value FROM app_settings WHERE key='deployment_data_contract'"
        ).fetchone()
        if stored_contract and stored_contract[0] != DATA_CONTRACT:
            return False
        for payload, preview in connection.execute(
            "SELECT payload_json, funding_preview_json FROM pending_operations"
        ):
            MutationBatch.model_validate_json(payload)
            OperationPreview.model_validate_json(preview)
        for kind, status, payload in connection.execute(
            "SELECT job_type, status, payload_json FROM scheduled_jobs"
        ):
            JobType(kind)
            JobStatus(status)
            if payload:
                JobPayload.model_validate_json(payload)
    return True


def main() -> int:
    try:
        command, *arguments = sys.argv[1:]
        if command == "contract" and not arguments:
            print(DATA_CONTRACT)
            return 0
        if command == "validate" and not arguments:
            Settings()
            return 0
        if command == "compatible" and len(arguments) == 1:
            return 0 if compatible(arguments[0], os.environ["DATABASE_URL"]) else 1
    except Exception:
        # No environment values, DB contents or validation payloads in deployment logs.
        pass
    print("Deployment preflight failed.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
