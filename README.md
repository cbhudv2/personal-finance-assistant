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
or paste secrets into issue reports. The standalone API check needs `CLOUDFLARE_API_KEY`
and `CLOUDFLARE_ACCOUNT_ID`:

```sh
uv run python -m app.ai.smoke
```

This explicitly invoked command makes two synthetic Cloudflare Workers AI requests and prints only
verification status. Automated tests mock HTTP and do not use your API credentials.
`uv run python -m app.main` now starts the Telegram long-polling runtime after validating
configuration and checking the database migration revision. Natural-language messages
call Cloudflare Workers AI; commands and confirmation buttons bypass it.
The default model is `@cf/zai-org/glm-4.7-flash`, with `CLOUDFLARE_ENABLE_THINKING=true`
and `CLOUDFLARE_TEMPERATURE=0.6`. The client sends the model's documented
`chat_template_kwargs` thinking controls and `max_completion_tokens=8192`. The endpoint
is constructed from your validated account ID at
`https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1/chat/completions`.
The shared AI request deadline remains 30 seconds. The client uses HTTPX with native
OpenAI-compatible tool calls and no provider SDK or AI framework.

The older NaraRouter diagnostic is retained separately for manual troubleshooting. It
requires its own `NARAROUTER_API_KEY` and is never used by the application:

To probe access and billing evidence for `auto/bynara`, `deepseek-v4.1-flash`,
`deepseek-v4-flash` and `deepseek-v4-pro`, run:

```sh
uv run python -m scripts.probe_nararouter_models
```

This explicitly invoked diagnostic reads the ignored `.env` and sends one request per
model using exactly the documented minimal body: `model` and a user message saying
`Hello`. Provider output/reasoning defaults apply; it adds no other model parameters.
It reads public pricing and the documented free MCP balance endpoint before/after,
without retries or Telegram/financial storage access. Output includes published PAYG
rates/flags, HTTP status, safe error type, token counts, any reported request cost, and
any observable account-balance delta. Published prices are separate from account-specific
free entitlements. A successful request or unchanged balance does not prove free access;
settlement delays and other account activity may affect deltas. HTTP 402 indicates credits
are required. TLS/network failure leaves billing unknown. HTTPS certificate verification
remains enabled. These probes do not verify native tool calling or production budgets.

For the migration from NaraRouter, add **CLOUDFLARE_API_KEY** and
**CLOUDFLARE_ACCOUNT_ID** to GitHub's **production** environment before pushing.
The key must be a Bearer API token with Workers AI Read/Edit permissions for that account.
Production no longer reads or uploads `MISTRAL_*` or `NARAROUTER_*` settings. Configure
the `CLOUDFLARE_*` entries from `.env.example` in the ignored local `.env` too.

## Delivery status

Phases 0–5 are implemented and verified locally. The Cloudflare migration has passed a
live synthetic native-tool round trip and a full synthetic expense-preparation check,
without Telegram messages or production records. Phase 1 provides the financial engine,
SQLite schema/migrations and internal preparation/confirmation services. Phase 2 adds
private-chat authorization, direct commands, inline confirmations, pending revision,
cancellation, expiry, conversation persistence and startup/shutdown wiring. Phase 3 adds
native Cloudflare Workers AI function calling, strict tool schemas, the last 15 preceding messages,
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
acceptance for the Cloudflare Workers AI migration requires the next successful deployment.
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

Fill the Telegram bot token, authorized private chat ID, Cloudflare account ID and
Workers AI Bearer token in the ignored `.env`.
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
preserves existing records. Commands work without a Cloudflare Workers AI network connection.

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

Natural-language requests first pass through a tools-disabled English normalization step.
The original text is retained and remains authoritative; changed numeric/currency literals
cause the English hint to be discarded. Original-language replies are preserved. The
last 15 conversational messages are sent as labelled reference data alongside a separate
current-request object, so old messages are not presented as fresh instructions. Native
tool calls execute sequentially with parallel calling disabled. Final formatting uses
a constrained JSON schema and a single bounded repair; valid fenced JSON is accepted.
Both stages share the same deadline/retry budget and cannot bypass inline confirmation.

An optional live agent verification uses only synthetic data in a separate temporary
database and sends no Telegram messages:

```sh
uv run python -m app.ai.verify_agent
```

It reads the local Cloudflare Workers AI credentials, overrides the migration database URL explicitly,
and checks groceries plus the shorthand/English/Montenegrin bakery regression cases.
Each must stage only the requested expense without changing confirmed balances or
repeating earlier requests. Automated tests continue to use mocked external APIs.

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
omitted. Scheduled reports use deterministic templates and do not call Cloudflare Workers AI.
