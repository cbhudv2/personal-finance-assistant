"""Metadata-only Docker/helper/SSH doubles for manual-reset script verification."""

import json
import os
import sys
from pathlib import Path

command, *arguments = sys.argv[1:]
scenario = os.environ.get("RESET_SCENARIO", "success")
with Path(os.environ["RESET_CALLS"]).open("a", encoding="utf-8") as output:
    output.write(json.dumps([command, *arguments]) + "\n")
if command in {"docker", "helper"}:
    assert os.environ["DOCKER_HOST"] == "unix://" + os.environ["XDG_RUNTIME_DIR"] + "/docker.sock"
    assert "DOCKER_CONTEXT" not in os.environ
if command == "helper":
    assert arguments == ["personal-finance-assistant", "down"]
    if scenario == "stop_failure":
        raise SystemExit(1)
if command == "docker":
    assert not any(value in arguments for value in ("-v", "--volumes", "prune"))
    if arguments[0] == "info" and scenario == "daemon_failure":
        raise SystemExit(1)
    if arguments[:2] == ["volume", "inspect"]:
        assert arguments[2] == "finance-assistant-data"
        if scenario == "missing_volume":
            raise SystemExit(1)
    if arguments[:2] == ["image", "inspect"] and scenario == "missing_image":
        raise SystemExit(1)
    if arguments[:2] == ["compose", "config"]:
        assert arguments == ["compose", "config", "--images"]
        print(os.environ["RESET_IMAGE"])
    if arguments[0] == "inspect":
        if arguments[arguments.index("--format") + 1] == "{{.Config.Image}}":
            print("previous-image" if scenario == "changed_image" else os.environ["RESET_IMAGE"])
        else:
            print(
                ""
                if scenario == "missing_mount"
                else "wrong-volume"
                if scenario == "wrong_volume"
                else "finance-assistant-data"
            )
    if arguments[0] == "ps" and scenario == "volume_in_use":
        print("another-active-container")
    if arguments[0] == "run":
        assert "type=volume,source=finance-assistant-data,target=/data" in arguments
        assert "none" == arguments[arguments.index("--network") + 1]
        assert "--rm" in arguments and "never" == arguments[arguments.index("--pull") + 1]
        code = sys.stdin.read()
        assert 'reset_database(Path("/data/finance.db"))' in code
        if scenario == "reset_failure":
            raise SystemExit(1)
    if arguments[:2] == ["compose", "up"]:
        assert "never" == arguments[arguments.index("--pull") + 1] and "--wait" in arguments
        if scenario == "restart_failure":
            raise SystemExit(1)
if command == "ssh":
    assert "StrictHostKeyChecking=yes" in arguments and "IdentitiesOnly=yes" in arguments
    if arguments[-1].startswith("bash "):
        assert "'RESET DATABASE'" in arguments[-1]
        if scenario == "remote_failure":
            raise SystemExit(1)
if command == "rsync":
    assert "--delete" not in arguments
    assert arguments[-3:-1] == ["scripts/reset-database.sh", "scripts/reset_database.py"]
    if scenario == "upload_failure":
        raise SystemExit(1)
