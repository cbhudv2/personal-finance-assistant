import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "ghcr.io/cbhudv2/personal-finance-assistant:" + "b" * 40 + "@sha256:" + "7" * 64


def shell_path(path):
    value = Path(path).resolve().as_posix()
    return "/" + value[0].lower() + value[2:] if os.name == "nt" else value


@pytest.fixture
def deployment(tmp_path):
    root = tmp_path / "deployment"
    root.mkdir()
    shutil.copy(ROOT / "docker-compose.yml", root / "compose.yaml")
    (root / ".env").write_text("APP_IMAGE=" + IMAGE + "\n")
    (root / "release.env").write_text("APP_IMAGE=previous-image\n", newline="\n")
    executable = tmp_path / "bin"
    executable.mkdir()
    for name, extra in (("docker", ""), ("deploy-app", "helper ")):
        path = executable / name
        path.write_text(
            '#!/usr/bin/env bash\nexec "$FAKE_PYTHON" "$FAKE_DOCKER" ' + extra + '"$@"\n',
            newline="\n",
        )
        path.chmod(0o755)
    flock = executable / "flock"
    flock.write_text(
        '#!/usr/bin/env bash\n[[ "$DEPLOY_SCENARIO" != lock_failure ]]\n', newline="\n"
    )
    flock.chmod(0o755)
    original = (tmp_path / "original-docker-config").as_posix()
    environment = {
        **os.environ,
        "PATH": str(executable) + os.pathsep + os.environ["PATH"],
        "FAKE_BIN": shell_path(executable),
        "FAKE_PYTHON": Path(sys.executable).as_posix(),
        "FAKE_DOCKER": (ROOT / "tests/fixtures/fake_docker.py").as_posix(),
        "DOCKER_CALLS": (tmp_path / "calls.jsonl").as_posix(),
        "DOCKER_CONFIG": original,
        "ORIGINAL_DOCKER_CONFIG": original,
        "DOCKER_HOST": "unix:///var/run/docker.sock",
        "DOCKER_CONTEXT": "wrong-context",
        "MSYS2_ENV_CONV_EXCL": "XDG_RUNTIME_DIR",
        "DEPLOY_HELPER": shell_path(executable / "deploy-app"),
        "DEPLOY_TEST_ROOT": root.as_posix(),
        "DEPLOY_TEST_IMAGE": IMAGE,
        "TEST_DEPLOY_SCRIPT": shell_path(ROOT / "scripts/deploy.sh"),
        "TEST_DEPLOY_ROOT": shell_path(root),
    }

    def run(scenario="success", image=IMAGE):
        bash = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else "bash"
        result = subprocess.run(
            [
                bash,
                "-c",
                'export PATH="$FAKE_BIN:$PATH"; exec bash "$TEST_DEPLOY_SCRIPT" '
                '"$TEST_IMAGE" "$TEST_DEPLOY_ROOT" cbhudv2',
            ],
            env={**environment, "DEPLOY_SCENARIO": scenario, "TEST_IMAGE": image},
            input="synthetic-registry-token",
            text=True,
            capture_output=True,
            timeout=30,
        )
        path = Path(environment["DOCKER_CALLS"])
        calls = (
            [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        )
        assert "synthetic-registry-token" not in result.stdout + result.stderr
        return result, calls

    return root, run


def test_deployment_uses_rootless_endpoint_existing_config_and_exact_helper(deployment):
    root, run = deployment
    result, calls = run()
    assert result.returncode == 0, result.stderr
    assert ["helper", "personal-finance-assistant", "deploy"] in calls
    assert (root / "release.env").read_text() == "APP_IMAGE=" + IMAGE + "\n"
    assert not any(call[0] in {"compose", "volume", "pull"} for call in calls)
    assert calls[-1] == ["logout", "ghcr.io"]


@pytest.mark.parametrize("scenario", ["pull_failure", "daemon_failure", "lock_failure"])
def test_failure_before_replacement_does_not_stop_previous_bot(deployment, scenario):
    root, run = deployment
    result, calls = run(scenario)
    assert result.returncode != 0
    assert ["helper", "personal-finance-assistant", "down"] not in calls
    assert (root / "release.env").read_text() == "APP_IMAGE=previous-image\n"


@pytest.mark.parametrize(
    "scenario", ["health_failure", "migration_failure", "helper_failure_after_start"]
)
def test_failed_new_container_stops_through_helper_without_rollback_or_volume_deletion(
    deployment, scenario
):
    root, run = deployment
    result, calls = run(scenario)
    assert result.returncode != 0
    assert ["helper", "personal-finance-assistant", "down"] in calls
    assert not any(call[0] == "volume" or "-v" in call or "--volumes" in call for call in calls)
    assert (root / "release.env").read_text() == "APP_IMAGE=previous-image\n"


def test_mutable_image_is_rejected_without_docker_or_helper_calls(deployment):
    _, run = deployment
    result, calls = run(image="ghcr.io/cbhudv2/personal-finance-assistant:latest")
    assert result.returncode == 2 and not calls
