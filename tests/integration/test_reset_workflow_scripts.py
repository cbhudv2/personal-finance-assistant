import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "ghcr.io/cbhudv2/personal-finance-assistant:" + "b" * 40 + "@sha256:" + "7" * 64


def posix(path):
    value = path.as_posix()
    return "/" + value[0].lower() + value[2:] if os.name == "nt" else value


@pytest.fixture
def reset_tools(tmp_path):
    directory = tmp_path / "bin"
    directory.mkdir()
    for name, command in (
        ("docker", "docker"),
        ("deploy-app", "helper"),
        ("ssh", "ssh"),
        ("rsync", "rsync"),
    ):
        executable = directory / name
        executable.write_text(
            '#!/usr/bin/env bash\nexec "$FAKE_PYTHON" "$FAKE_RESET" ' + command + ' "$@"\n',
            newline="\n",
        )
        executable.chmod(0o755)
    lock = directory / "flock"
    lock.write_text('#!/usr/bin/env bash\n[[ "$RESET_SCENARIO" != lock_failure ]]\n', newline="\n")
    lock.chmod(0o755)
    runner = tmp_path / "runner"
    runner.mkdir()
    environment = {
        **os.environ,
        "FAKE_BIN": posix(directory),
        "FAKE_PYTHON": Path(sys.executable).as_posix(),
        "FAKE_RESET": (ROOT / "tests/fixtures/fake_reset_tools.py").as_posix(),
        "RESET_CALLS": (tmp_path / "calls.jsonl").as_posix(),
        "RESET_IMAGE": IMAGE,
        "MSYS2_ENV_CONV_EXCL": "XDG_RUNTIME_DIR",
        "MSYS2_ARG_CONV_EXCL": "*",
        "DEPLOY_HELPER": posix(directory / "deploy-app"),
        "VPS_HOST": "synthetic.example",
        "VPS_USER": "deploy",
        "VPS_PORT": "2222",
        "VPS_SSH_PRIVATE_KEY": "synthetic-private-key",
        "VPS_KNOWN_HOSTS": "synthetic-host-key",
        "GITHUB_RUN_ID": "123",
        "GITHUB_RUN_ATTEMPT": "1",
        "RUNNER_TEMP": runner.as_posix(),
    }

    def run(script, scenario="success", arguments=(), confirmation="RESET DATABASE"):
        bash = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else "bash"
        result = subprocess.run(
            [
                bash,
                "-c",
                'export PATH="$FAKE_BIN:$PATH"; exec bash "$@"',
                "reset-test",
                str(script),
                *arguments,
            ],
            cwd=ROOT,
            env={**environment, "RESET_SCENARIO": scenario, "CONFIRMATION": confirmation},
            capture_output=True,
            text=True,
            timeout=30,
        )
        path = Path(environment["RESET_CALLS"])
        calls = (
            [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        )
        assert "synthetic-private-key" not in result.stdout + result.stderr
        return result, calls

    return run, runner


@pytest.fixture
def remote_reset(tmp_path, reset_tools):
    root = tmp_path / "app"
    source = root / ".reset-123-1"
    source.mkdir(parents=True)
    for name in ("reset-database.sh", "reset_database.py"):
        shutil.copy(ROOT / "scripts" / name, source / name)
    (root / ".env").write_text("SYNTHETIC_CONFIGURATION=retained\n")
    (root / "compose.yaml").write_text("# Synthetic compose\n")
    run, _ = reset_tools

    def execute(scenario="success", confirmation="RESET DATABASE"):
        return run(posix(source / "reset-database.sh"), scenario, (confirmation, posix(root)))

    return execute, root, source


def test_remote_reset_orders_stop_reset_restart_and_preserves_configuration(remote_reset):
    run, root, source = remote_reset
    result, calls = run()
    assert result.returncode == 0, result.stderr
    stop = calls.index(["helper", "personal-finance-assistant", "down"])
    wipe = next(index for index, call in enumerate(calls) if call[:2] == ["docker", "run"])
    restart = next(
        index for index, call in enumerate(calls) if call[:3] == ["docker", "compose", "up"]
    )
    assert stop < wipe < restart
    assert (root / ".env").read_text() == "SYNTHETIC_CONFIGURATION=retained\n"
    assert (root / "compose.yaml").exists() and not source.exists()


@pytest.mark.parametrize(
    "scenario",
    [
        "daemon_failure",
        "missing_volume",
        "missing_image",
        "wrong_volume",
        "missing_mount",
        "changed_image",
        "stop_failure",
        "lock_failure",
    ],
)
def test_remote_preflight_or_stop_failure_never_runs_reset(remote_reset, scenario):
    run, _, _ = remote_reset
    result, calls = run(scenario)
    assert result.returncode != 0
    assert not any(call[:2] == ["docker", "run"] for call in calls)


def test_other_volume_user_blocks_wipe_and_restart(remote_reset):
    run, _, _ = remote_reset
    result, calls = run("volume_in_use")
    assert result.returncode != 0
    assert not any(
        call[:2] == ["docker", "run"] or call[:3] == ["docker", "compose", "up"] for call in calls
    )


@pytest.mark.parametrize("scenario", ["reset_failure", "restart_failure"])
def test_remote_failure_attempts_restart_and_still_fails(remote_reset, scenario):
    run, _, _ = remote_reset
    result, calls = run(scenario)
    assert result.returncode != 0
    assert any(call[:3] == ["docker", "compose", "up"] for call in calls)


def test_remote_wrong_confirmation_never_connects_to_docker(remote_reset):
    run, _, _ = remote_reset
    result, calls = run(confirmation="no")
    assert result.returncode == 2 and not calls


@pytest.mark.parametrize("scenario", ["success", "upload_failure", "remote_failure"])
def test_runner_reuses_strict_ssh_and_cleans_credentials(reset_tools, scenario):
    run, runner = reset_tools
    result, calls = run("scripts/run-database-reset.sh", scenario)
    assert (result.returncode == 0) == (scenario == "success"), result.stderr
    assert not list(runner.iterdir())
    assert calls[0][0] == "ssh" and calls[1][0] == "rsync"


def test_runner_wrong_confirmation_never_uses_ssh(reset_tools):
    run, runner = reset_tools
    result, calls = run("scripts/run-database-reset.sh", confirmation="no")
    assert result.returncode == 2 and not calls and not list(runner.iterdir())
