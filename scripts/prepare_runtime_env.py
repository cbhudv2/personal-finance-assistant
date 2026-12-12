"""Write raw Compose environment values without logging or interpolating secrets."""

import os
import re
import sys
from pathlib import Path


def write_environment(path: Path, source: dict[str, str]) -> None:
    values = {
        key: source.get(key, "")
        for key in (
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_CHAT_ID",
            "CLOUDFLARE_API_KEY",
            "CLOUDFLARE_ACCOUNT_ID",
        )
    }
    if any(not value.strip() for value in values.values()):
        raise ValueError("Required runtime secret is missing")
    if not re.fullmatch(r"[a-fA-F0-9]{32}", values["CLOUDFLARE_ACCOUNT_ID"]):
        raise ValueError("A valid Cloudflare account ID is required")
    values.update(
        {
            "CLOUDFLARE_MODEL": source.get("CLOUDFLARE_MODEL") or "@cf/zai-org/glm-4.7-flash",
            "CLOUDFLARE_ENABLE_THINKING": "true",
            "CLOUDFLARE_TEMPERATURE": "0.6",
            "APP_ENV": "production",
            "DATABASE_URL": "sqlite+aiosqlite:////data/finance.db",
            "TIMEZONE": "Europe/Podgorica",
            "LOG_LEVEL": "INFO",
        }
    )
    if "IMAGE_REF" in source:
        image, sha = source["IMAGE_REF"], source.get("GITHUB_SHA", "")
        if not re.fullmatch(r"[a-f0-9]{40}", sha) or not re.fullmatch(
            rf"ghcr\.io/[a-z0-9._-]+/personal-finance-assistant:{sha}@sha256:[a-f0-9]{{64}}", image
        ):
            raise ValueError("An immutable image matching the tested commit is required")
        values.update({"APP_IMAGE": image, "IMAGE_TAG": sha})
    if any("\n" in value or "\r" in value or "\x00" in value for value in values.values()):
        raise ValueError("Runtime settings must be single-line values")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
        output.write("".join(f"{key}={value}\n" for key, value in values.items()))


if __name__ == "__main__":
    try:
        write_environment(Path(sys.argv[1]), dict(os.environ))
    except (OSError, ValueError, IndexError):
        print("Runtime environment preparation failed; check required secrets.", file=sys.stderr)
        raise SystemExit(1) from None
