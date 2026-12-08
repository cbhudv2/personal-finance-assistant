import pytest

from scripts.prepare_runtime_env import write_environment


def settings():
    return {
        "TELEGRAM_BOT_TOKEN": "123456:synthetic-token",
        "TELEGRAM_CHAT_ID": "12345",
        "NARAROUTER_API_KEY": "synthetic-$key'with#literal=characters",
    }


def test_secret_values_are_preserved_without_shell_or_compose_interpolation(tmp_path, capsys):
    path = tmp_path / ".env"
    write_environment(path, settings())
    raw = dict(line.split("=", 1) for line in path.read_text().splitlines())
    assert all(raw[key] == value for key, value in settings().items())
    assert raw["DATABASE_URL"] == "sqlite+aiosqlite:////data/finance.db"
    assert raw["NARAROUTER_MODEL"] == "glm-5.3-flash-abliterated"
    assert raw["NARAROUTER_BASE_URL"] == "https://router.bynara.id/v1"
    assert raw["NARAROUTER_REASONING_EFFORT"] == "high"
    assert raw["NARAROUTER_TEMPERATURE"] == "0.6"
    assert not capsys.readouterr().out
    with pytest.raises(FileExistsError):
        write_environment(path, settings())


@pytest.mark.parametrize(
    "value", ["", " ", "synthetic\nAPP_ENV=test", "synthetic\rfoo", "bad\x00key"]
)
def test_missing_or_multiline_secrets_fail_before_writing(tmp_path, value):
    source = {**settings(), "NARAROUTER_API_KEY": value}
    path = tmp_path / ".env"
    with pytest.raises(ValueError):
        write_environment(path, source)
    assert not path.exists()


def test_provider_settings_override_defaults_and_old_secret_is_not_uploaded(tmp_path):
    path = tmp_path / ".env"
    write_environment(
        path,
        {
            **settings(),
            "NARAROUTER_MODEL": "synthetic-model-override",
            "NARAROUTER_BASE_URL": "https://synthetic.example/v1",
            "MISTRAL_API_KEY": "old-provider-secret",
        },
    )
    raw = path.read_text()
    assert "NARAROUTER_MODEL=synthetic-model-override" in raw
    assert "NARAROUTER_BASE_URL=https://synthetic.example/v1" in raw
    assert "MISTRAL_API_KEY" not in raw and "old-provider-secret" not in raw


def test_helper_environment_contains_sha_and_digest_pinned_image(tmp_path):
    sha = "b" * 40
    image = "ghcr.io/cbhudv2/personal-finance-assistant:" + sha + "@sha256:" + "7" * 64
    path = tmp_path / ".env"
    write_environment(path, {**settings(), "GITHUB_SHA": sha, "IMAGE_REF": image})
    values = dict(line.split("=", 1) for line in path.read_text().splitlines())
    assert values["APP_IMAGE"] == image and values["IMAGE_TAG"] == sha


def test_helper_environment_rejects_image_from_different_commit(tmp_path):
    path = tmp_path / ".env"
    with pytest.raises(ValueError):
        write_environment(
            path,
            {
                **settings(),
                "GITHUB_SHA": "a" * 40,
                "IMAGE_REF": "ghcr.io/cbhudv2/personal-finance-assistant:latest",
            },
        )
    assert not path.exists()
