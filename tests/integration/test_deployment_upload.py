import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("scenario", ["success", "rsync_failure", "deployment_failure"])
def test_real_upload_script_protects_files_uses_strict_ssh_and_cleans_runner(tmp_path, scenario):
    executable = tmp_path / "bin"
    executable.mkdir()
    for command in ("ssh", "rsync"):
        path = executable / command
        path.write_text(
            '#!/usr/bin/env bash\nexec "$FAKE_PYTHON" "$FAKE_UPLOAD" ' + command + ' "$@"\n',
            newline="\n",
        )
        path.chmod(0o755)
    temporary = tmp_path / "runner"
    temporary.mkdir()
    environment = {
        **os.environ,
        "PATH": str(executable)
        + os.pathsep
        + str(Path(sys.executable).parent)
        + os.pathsep
        + os.environ["PATH"],
        "RUNNER_TEMP": temporary.as_posix(),
        "FAKE_PYTHON": Path(sys.executable).as_posix(),
        "FAKE_BIN": "/" + executable.as_posix()[0].lower() + executable.as_posix()[2:]
        if os.name == "nt"
        else executable.as_posix(),
        "FAKE_UPLOAD": (ROOT / "tests/fixtures/fake_upload.py").as_posix(),
        "UPLOAD_CALLS": (tmp_path / "calls.jsonl").as_posix(),
        "UPLOAD_SCENARIO": scenario,
        "VPS_HOST": "synthetic.example",
        "VPS_USER": "deploy",
        "VPS_PORT": "2222",
        "VPS_SSH_PRIVATE_KEY": "synthetic-ssh-private-key",
        "VPS_KNOWN_HOSTS": "synthetic.example ssh-ed25519 synthetic-host-key",
        "GITHUB_SHA": "b" * 40,
        "GITHUB_RUN_ID": "1",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_ACTOR": "cbhudv2",
        "GHCR_TOKEN": "synthetic-registry-token",
        "IMAGE_REF": "ghcr.io/cbhudv2/personal-finance-assistant:"
        + "b" * 40
        + "@sha256:"
        + "7" * 64,
        "TELEGRAM_BOT_TOKEN": "123456:synthetic-bot-token",
        "TELEGRAM_CHAT_ID": "12345",
        "CLOUDFLARE_ACCOUNT_ID": "a" * 32,
        "CLOUDFLARE_API_KEY": "synthetic-$key'with#literal=characters",
    }
    bash = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else "bash"
    result = subprocess.run(
        [bash, "-c", 'export PATH="$FAKE_BIN:$PATH"; exec bash scripts/upload-deploy.sh'],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert (result.returncode == 0) == (scenario == "success"), result.stderr
    assert not list(temporary.iterdir())
    for key in ("GHCR_TOKEN", "TELEGRAM_BOT_TOKEN", "CLOUDFLARE_API_KEY", "VPS_SSH_PRIVATE_KEY"):
        assert environment[key] not in result.stdout + result.stderr
    calls = [
        json.loads(line) for line in Path(environment["UPLOAD_CALLS"]).read_text().splitlines()
    ]
    assert [call["command"] for call in calls[:2]] == ["ssh", "rsync"]
    assert "-p" in calls[0]["arguments"] and "2222" in calls[0]["arguments"]
