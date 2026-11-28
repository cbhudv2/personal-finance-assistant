"""Docker/helper process doubles for the verified rootless VPS helper interface."""

import json
import os
import sys
from pathlib import Path

arguments = sys.argv[1:]
scenario = os.environ.get("DEPLOY_SCENARIO", "success")
root = Path(os.environ["DEPLOY_TEST_ROOT"])
assert os.environ["DOCKER_HOST"] == "unix://" + os.environ["XDG_RUNTIME_DIR"] + "/docker.sock"
assert os.environ["XDG_RUNTIME_DIR"].startswith("/run/user/")
assert os.environ["DOCKER_CONFIG"] == os.environ["ORIGINAL_DOCKER_CONFIG"]
assert "DOCKER_CONTEXT" not in os.environ
with Path(os.environ["DOCKER_CALLS"]).open("a", encoding="utf-8") as output:
    output.write(json.dumps(arguments) + "\n")
new = (root / "new-container").exists()
image = os.environ["DEPLOY_TEST_IMAGE"]
if arguments[0] == "login":
    assert sys.stdin.read() == "synthetic-registry-token"
if arguments[0] == "info" and scenario == "daemon_failure":
    raise SystemExit(1)
if arguments[0] == "helper":
    assert arguments[1] == "personal-finance-assistant"
    if arguments[2] == "deploy":
        if scenario == "pull_failure":
            raise SystemExit(1)
        (root / "new-container").touch()
        if scenario == "helper_failure_after_start":
            raise SystemExit(1)
    elif arguments[2] == "down":
        (root / "new-container").unlink(missing_ok=True)
    else:
        raise AssertionError("Unexpected helper action")
if arguments[0] == "inspect":
    template = arguments[arguments.index("--format") + 1]
    if template == "{{.Id}}":
        print("new-container" if new else "old-container")
    elif template == "{{.Config.Image}}":
        print(image if new else "previous-image")
    else:
        assert new
        status = (
            "exited unhealthy"
            if scenario in {"health_failure", "migration_failure"}
            else "running healthy"
        )
        print(image + " " + status)
