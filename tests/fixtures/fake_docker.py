"""Docker process double for exercising the real Bash deployment control flow."""

import json
import os
import sys
from pathlib import Path

arguments = sys.argv[1:]
scenario = os.environ.get("DEPLOY_SCENARIO", "success")
with Path(os.environ["DOCKER_CALLS"]).open("a", encoding="utf-8") as output:
    output.write(json.dumps(arguments) + "\n")
if arguments[:2] == ["container", "inspect"]:
    raise SystemExit(0 if scenario == "unmanaged" and arguments[-1] == "finance-assistant" else 1)
if arguments[0] == "ps":
    if scenario == "migration_status_unknown":
        raise SystemExit(1)
    if scenario == "migration_still_running":
        print("running")
if arguments[0] == "pull" and scenario == "pull_failure":
    raise SystemExit(1)
if arguments[0] == "inspect":
    old = arguments[-1].startswith("old-")
    failed = scenario in {"health_failure", "incompatible", "rollback_failure", "stop_failure"}
    print(
        "running unhealthy"
        if (failed and not old or old and scenario == "rollback_failure")
        else "running healthy"
    )
if arguments[0] == "compose":
    directory = arguments[arguments.index("--project-directory") + 1]
    old = directory.split("/")[-1].startswith("a" * 40)
    command = arguments[arguments.index("-f") + 2 :]
    if command[0] == "config" and scenario == "config_failure":
        raise SystemExit(1)
    if command[0] == "stop" and not old and scenario == "stop_failure":
        raise SystemExit(1)
    if command[0] == "ps":
        print("old-container" if old else "new-container")
    if command[0] == "run":
        if command[-1] == "contract":
            print("finance-v1")
        if "compatible" in command and scenario == "incompatible":
            raise SystemExit(1)
        if "alembic" in command and scenario in {
            "migration_failure",
            "migration_still_running",
            "migration_status_unknown",
        }:
            raise SystemExit(1)
    if command[0] == "up" and not old and scenario == "start_failure":
        raise SystemExit(1)
