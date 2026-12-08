# PfA

Single-user Telegram personal finance assistant. The authoritative requirements are in
[the technical specification](docs/TECHNICAL_SPEC.md); implementation follows its phased roadmap.

## Development

Use Python 3.12 and uv 0.9.13:

```sh
uv sync --locked --group dev
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest
```

On a machine without Python, uv can install it with `uv python install 3.12`.
This workspace also has an ignored `.tools/uv/uv.exe` bootstrap. On Windows PowerShell,
use `& .tools/uv/uv.exe` in place of `uv` when uv is not on PATH. Workspace-local cache
and Python directories can be selected with `UV_CACHE_DIR=.cache/uv` and
`UV_PYTHON_INSTALL_DIR=.tools/python` (use absolute paths).

Copy `.env.example` to `.env` and populate required settings locally. Never commit `.env`
or paste secrets into issue reports. The standalone API check needs only `NARAROUTER_API_KEY`:

```sh
uv run python -m app.ai.smoke
```

This explicitly invoked command makes two synthetic NaraRouter requests and prints only
verification status. Automated tests mock HTTP and do not use your API credentials.
`uv run python -m app.main` now starts the Telegram long-polling runtime after validating
configuration and checking the database migration revision. Natural-language messages
call NaraRouter; commands and confirmation buttons bypass it.
The default model is `glm-5.3-flash-abliterated`, with `NARAROUTER_REASONING_EFFORT=high` and
`NARAROUTER_TEMPERATURE=0.6`. Deployment explicitly supplies these reasoning and temperature
settings. `NARAROUTER_BASE_URL` defaults to `https://router.bynara.id/v1`. The shared AI
request deadline remains 30 seconds. The client uses HTTPX with OpenAI-compatible native
tool calls and no provider SDK or AI framework.

For the migration from Mistral, add **NARAROUTER_API_KEY** to GitHub's **production**
environment before pushing these changes. The old `MISTRAL_API_KEY` is no longer read
or uploaded. For local use, replace the old Mistral settings in your ignored `.env` with
the `NARAROUTER_*` entries from `.env.example`. Never reuse a Mistral key for NaraRouter.

## Delivery status

Phases 0–5 are implemented and verified locally. The original Phase 0 Mistral live
function-calling check passed before the provider migration; NaraRouter account/model
access and live function calling require a new explicit smoke check. Phase 1 provides the financial engine,
SQLite schema/migrations and internal preparation/confirmation services. Phase 2 adds
private-chat authorization, direct commands, inline confirmations, pending revision,
cancellation, expiry, conversation persistence and startup/shutdown wiring. Phase 3 adds
native NaraRouter function calling, strict tool schemas, the last 15 preceding messages,
natural-language creation/editing/deletion and grounded ledger queries.
AI replies render Markdown headings, emphasis, lists and code using native Telegram
formatting, including valid formatting across long-message splits.
Phase 4 adds local-time scheduling, automatic closing notifications, weekly/monthly
reports, conditional daily reminders and durable restart recovery. Phase 5 adds
savings-only purchase forecasts, period comparisons and numerical spending observations.

See [implementation decisions and acceptance evidence](docs/IMPLEMENTATION.md).
Local checks and each phase's acceptance criteria gate development progress. GitHub Actions
only builds, publishes and deploys pushes to main; quality checks are run locally before commit.
Phase 6 deployment code is implemented: a non-root Docker image, persistent SQLite
Compose volume and a commit-pinned GitHub Actions → GHCR → VPS pipeline. Container/VPS
acceptance for the NaraRouter migration requires the next successful deployment.
See [deployment setup, required secrets and operations](docs/DEPLOYMENT.md).
Deployment uses the existing Wardrobe rootless VPS helper with app name
`personal-finance-assistant`; container startup applies migrations before polling.

## Development database

Create `.cache` first, then create/update the development schema explicitly with
`uv run alembic upgrade head`.
Without an exported `DATABASE_URL`, Alembic uses the ignored `.cache/migration-dev.db`.
Alembic does not load local `.env`; export `DATABASE_URL` to migrate a different database.
Application persistence rejects an unmigrated or mismatched schema and never creates
tables automatically. The initial schema's destructive downgrade is disabled.

## Running locally

Fill the Telegram bot token, authorized private chat ID and NaraRouter key in ignored `.env`.
For a local development database, use the same exported URL for migration and runtime.
PowerShell example:

```powershell
New-Item -ItemType Directory -Force .cache | Out-Null
$env:DATABASE_URL = 'sqlite+aiosqlite:///.cache/finance.db'
uv run alembic upgrade head
uv run python -m app.main
```

On Linux/macOS, use `mkdir -p .cache` and
`export DATABASE_URL=sqlite+aiosqlite:///.cache/finance.db` before the same uv commands.
Use only one running poller for a bot token. Stop it with Ctrl+C; Linux also supports
SIGTERM. No live Telegram session was started during automated verification.

Available commands are `/start`, `/balance`, `/today`, `/week`, `/month` and `/help`.
Only the configured private chat **and** matching sender are authorized. `/start`
preserves existing records. Commands work without a NaraRouter network connection.

You can now write “I received my salary today, €800,” “I spent $30 on groceries,” or
“How much have I spent this month?” All currency labels are interpreted as EUR. You can
request changes/deletion of confirmed records; ambiguous references require clarification.
Select Edit on a pending proposal and describe its corrections in natural language.

Each message produces at most one pending financial operation. Prepared batches are
displayed with one versioned keyboard; only authenticated inline callbacks commit them.
Natural-language messages never commit financial changes. Eligible pending expenses
have user-controlled forecast exclusion buttons. Exclusion changes only the forecast pace;
the expense continues to reduce balances and appear in actual reports.

Revision `0002` adds a nullable `presented_version` column without rebuilding financial
tables. Revisions must be displayed successfully before their buttons can commit them.
Apply migrations before starting the replacement runtime. Pending records and confirmed
financial history survive restart; overdue proposals expire without affecting balances.

Revision `0003` adds incoming-message deduplication and operation receipts using nullable
columns plus a unique index. Apply `uv run alembic upgrade head` before running this version.
AI requests default to a 30-second overall timeout, five tool rounds and two transient
retries shared across the request. Commands and buttons remain usable during AI failure.

An optional live agent verification uses only synthetic data in a separate temporary
database and sends no Telegram messages:

```sh
uv run python -m app.ai.verify_agent
```

It reads the local NaraRouter credentials, overrides the migration database URL explicitly,
and checks that a “$30 groceries” request stages a 3000-cent expense without changing
confirmed balances. Automated tests continue to use mocked external APIs.

## Automation and intelligence

All schedules use **Europe/Podgorica** local time, including daylight saving changes:

- First day at 00:00: close the previous month and notify the savings transfer, including zero.
- First day at 09:00: report the previous month's income, expenses, categories, actual net
  savings, savings rate, closing savings and supported observations.
- Sunday at 18:00: report Monday–Sunday spending confirmed by that cutoff and comparable
  prior-week figures. Later entries remain visible in queries and monthly reports.
- Every day at 21:00: send a reminder if no confirmed expense has today's effective date.

Startup reconstructs all missed financial closings, then recovers only the latest due
unnotified weekly report, labelled recovered/recomputed. Older weekly backlog and missed
monthly/closing/daily notifications are skipped. Delivery progress is stored separately
from financial execution; retrying delivery never repeats a savings transfer. Telegram
acceptance followed by a crash before recording progress can still duplicate a notification.

Revision `0004` adds notification payload and delivery progress columns without rebuilding
financial tables. Apply `uv run alembic upgrade head` before starting the new runtime.

Ask “When can I afford a €600 TV?”, “Compare October and November”, or “Which category
did I spend most on last month?” These read-only tools calculate from confirmed records.
Forecasts use current accumulated savings and the last three completed tracked calendar
months. An initial partial tracking month is excluded; empty complete months count. One
or two eligible months carry a limited-history warning. With insufficient history or a
nonpositive pace and a remaining gap, no date is predicted. Available everyday money is
excluded. Dates assume historical pace continues and are not guarantees. No goal is saved.

Comparisons return absolute/category changes and null percentages for zero baselines.
Observations include supporting figures, periods and ties; unsupported comparisons are
omitted. Scheduled reports use deterministic templates and do not call NaraRouter.
