"""Fake SSH/rsync, asserting secret files without exposing their contents."""

import json
import os
import sys
from pathlib import Path

command, *arguments = sys.argv[1:]
with Path(os.environ["UPLOAD_CALLS"]).open("a", encoding="utf-8") as output:
    output.write(json.dumps({"command": command, "arguments": arguments}) + "\n")
if command == "rsync":
    assert "--delete" not in arguments
    bundle = Path(arguments[-2])
    assert (bundle / "compose.yaml").exists() and (bundle / "deploy.sh").exists()
    values = dict(line.split("=", 1) for line in (bundle / ".env").read_text().splitlines())
    assert values["CLOUDFLARE_API_KEY"] == os.environ["CLOUDFLARE_API_KEY"]
    assert values["CLOUDFLARE_ACCOUNT_ID"] == os.environ["CLOUDFLARE_ACCOUNT_ID"]
    assert not any(key.startswith(("MISTRAL_", "NARAROUTER_")) for key in values)
    assert values["APP_IMAGE"] == os.environ["IMAGE_REF"]
    assert values["IMAGE_TAG"] == os.environ["GITHUB_SHA"]
    assert arguments[-1].endswith("/srv/apps/personal-finance-assistant/")
    if os.environ.get("UPLOAD_SCENARIO") == "rsync_failure":
        raise SystemExit(1)
if command == "ssh":
    assert "StrictHostKeyChecking=yes" in arguments and "IdentitiesOnly=yes" in arguments
    if arguments[-1].startswith("bash "):
        assert sys.stdin.read() == os.environ["GHCR_TOKEN"]
        if os.environ.get("UPLOAD_SCENARIO") == "deployment_failure":
            raise SystemExit(1)
