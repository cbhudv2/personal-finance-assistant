import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OLD = "a" * 40 + "-1-1"
NEW = "b" * 40 + "-2-1"
IMAGE = "ghcr.io/cbhudv2/personal-finance-assistant:" + "b" * 40 + "@sha256:" + "7" * 64


def bash():
    if os.name == "nt":
        return "C:/Program Files/Git/bin/bash.exe"
    return shutil.which("bash") or "bash"


def shell_path(path):
    value = Path(path).resolve().as_posix()
    return "/" + value[0].lower() + value[2:] if os.name == "nt" else value


@pytest.fixture
def deployment(tmp_path):
    root = tmp_path / "deployment"
    for release in (OLD, NEW):
        directory = root / "releases" / release
        directory.mkdir(parents=True)
        shutil.copy(ROOT / "scripts/deploy.sh", directory / "deploy.sh")
        shutil.copy(ROOT / "docker-compose.yml", directory / "docker-compose.yml")
        (directory / ".env").write_text("MISTRAL_API_KEY=synthetic\n")
        (directory / "release.env").write_text("APP_IMAGE=synthetic\n")
    (root / "current.release").write_text(OLD + "\n", newline="\n")
    executable = tmp_path / "bin"
    executable.mkdir()
    docker = executable / "docker"
    docker.write_text(
        '#!/usr/bin/env bash\nexec "$FAKE_PYTHON" "$FAKE_DOCKER" "$@"\n', newline="\n"
    )
    docker.chmod(0o755)
    flock = executable / "flock"
    flock.write_text(
        '#!/usr/bin/env bash\n[[ "$DEPLOY_SCENARIO" != lock_failure ]]\n', newline="\n"
    )
    flock.chmod(0o755)
    environment = {
        **os.environ,
        "PATH": str(executable) + os.pathsep + os.environ["PATH"],
        "FAKE_PYTHON": Path(sys.executable).as_posix(),
        "FAKE_DOCKER": (ROOT / "tests/fixtures/fake_docker.py").as_posix(),
        "DOCKER_CALLS": (tmp_path / "calls.jsonl").as_posix(),
    }

    def run(scenario="success", image=IMAGE):
        result = subprocess.run(
            [
                bash(),
                shell_path(root / "releases" / NEW / "deploy.sh"),
                image,
                shell_path(root),
                "cbhudv2",
            ],
            env={**environment, "DEPLOY_SCENARIO": scenario},
            input="synthetic-registry-token",
            text=True,
            capture_output=True,
            timeout=30,
        )
        log = Path(environment["DOCKER_CALLS"])
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return result, calls

    return root, run


def compose_commands(calls):
    return [
        (call[call.index("--project-directory") + 1].split("/")[-1], call[call.index("-f") + 2 :])
        for call in calls
        if call[0] == "compose"
    ]


def test_success_pulls_before_stop_migrates_before_start_and_records_release(deployment):
    root, run = deployment
    result, calls = run()
    assert result.returncode == 0, result.stderr
    commands = compose_commands(calls)
    stopping = next(
        i
        for i, (release, command) in enumerate(commands)
        if release == OLD and command[0] == "stop"
    )
    migration = next(i for i, (_, command) in enumerate(commands) if "alembic" in command)
    starting = next(i for i, (_, command) in enumerate(commands) if command[0] == "up")
    assert stopping < migration < starting
    pull_index = next(i for i, call in enumerate(calls) if call[0] == "pull")
    stop_index = next(i for i, call in enumerate(calls) if "stop" in call)
    assert pull_index < stop_index
    assert (root / "current.release").read_text().strip() == NEW
    assert not any(call[0] == "volume" or "down" in call for call in calls)
    assert "synthetic-registry-token" not in result.stdout + result.stderr
    assert not list(root.glob(".registry.*"))


@pytest.mark.parametrize("scenario", ["pull_failure", "config_failure", "lock_failure"])
def test_preflight_failure_leaves_previous_poller_and_release_untouched(deployment, scenario):
    root, run = deployment
    result, calls = run(scenario)
    assert result.returncode != 0
    assert not any(
        command[0] in {"stop", "up"} or "alembic" in command
        for _, command in compose_commands(calls)
    )
    assert (root / "current.release").read_text().strip() == OLD


@pytest.mark.parametrize("scenario", ["health_failure", "migration_failure", "start_failure"])
def test_failed_replacement_rolls_back_only_after_compatibility_check_and_still_fails(
    deployment, scenario
):
    root, run = deployment
    result, calls = run(scenario)
    assert result.returncode != 0
    commands = compose_commands(calls)
    compatibility = next(i for i, (_, command) in enumerate(commands) if "compatible" in command)
    rollback = next(
        i for i, (release, command) in enumerate(commands) if release == OLD and command[0] == "up"
    )
    replacement_stop = next(
        i
        for i, (release, command) in enumerate(commands)
        if release == NEW and command[0] == "stop"
    )
    assert replacement_stop < compatibility < rollback
    assert (root / "current.release").read_text().strip() == OLD


@pytest.mark.parametrize(
    "scenario",
    ["incompatible", "stop_failure", "migration_still_running", "migration_status_unknown"],
)
def test_unsafe_rollback_is_refused(deployment, scenario):
    root, run = deployment
    result, calls = run(scenario)
    assert result.returncode != 0
    assert not any(
        release == OLD and command[0] == "up" for release, command in compose_commands(calls)
    )
    assert (root / "current.release").read_text().strip() == OLD


def test_failed_rollback_health_stops_old_container_and_keeps_failed_status(deployment):
    _, run = deployment
    result, calls = run("rollback_failure")
    assert result.returncode != 0
    commands = compose_commands(calls)
    assert commands[-1][0] == OLD and commands[-1][1][0] == "stop"


def test_mutable_tag_is_rejected_before_docker_is_used(deployment):
    _, run = deployment
    result, calls = run(image="ghcr.io/cbhudv2/personal-finance-assistant:latest")
    assert result.returncode == 2 and not calls


def test_first_deploy_and_unmanaged_container_refusal(deployment):
    root, run = deployment
    (root / "current.release").unlink()
    result, calls = run("unmanaged")
    assert result.returncode != 0
    assert not any("alembic" in command for _, command in compose_commands(calls))
    assert not (root / "current.release").exists()
    result, _ = run()
    assert result.returncode == 0, result.stderr
    assert (root / "current.release").read_text().strip() == NEW
