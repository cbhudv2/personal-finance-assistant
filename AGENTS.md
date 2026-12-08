# AGENTS.md

## Project purpose

Build a single-user AI personal finance assistant that communicates through Telegram and uses NaraRouter's `glm-5.3-flash-abliterated` model for natural language understanding.

The application is a Python modular monolith using SQLite, aiogram, NaraRouter's OpenAI-compatible Chat Completions API with native function calling, HTTPX and APScheduler. It is deployed to a Linux VPS using Docker Compose and GitHub Actions CI/CD.

## Source of truth

The technical specification in `docs/TECHNICAL_SPEC.md` is the authoritative description of business requirements and architecture.

Do not invent new business rules or introduce unrequested features.

## Mandatory architectural constraints

1. Financial calculations must be deterministic backend operations.
2. The AI may prepare mutations but must never directly commit them.
3. Every user-requested financial mutation requires Telegram inline-button confirmation.
4. Monthly closing is automatic and does not require confirmation.
5. All monetary values are stored as integer EUR cents.
6. Available and savings balances must never become negative.
7. SQLite confirmed transactions are the authoritative financial source of truth.
8. Pending operations must never affect financial balances.
9. Multiple transactions in one message are committed atomically.
10. Historical corrections must trigger financial replay.
11. Savings withdrawals require explicit authorization.
12. All financial mutations must be transactional and idempotent.
13. Never use arbitrary AI-generated SQL.
14. Do not introduce microservices, vector databases or unnecessary AI frameworks.
15. Preserve the SQLite Docker volume during every deployment.

## Implementation requirements

Implement the project phase by phase according to the technical specification.

Before completing a phase:

- Write automated tests.
- Run linting and formatting checks.
- Run static type checking.
- Run the complete test suite.
- Verify all acceptance criteria for that phase.
- Document important implementation decisions.

Use mocked external APIs in automated tests.

Keep business logic independent from Telegram and NaraRouter.

Never commit production secrets.

Use Alembic for database migrations and maintain backward compatibility where practical.

## Definition of done

A feature is complete only when it satisfies the technical specification, handles relevant edge cases, includes automated tests and passes local lint, formatting, static type checking and the complete test suite. Per the user's deployment policy, GitHub Actions only builds, publishes and deploys; do not add hosted lint, type, test or image-smoke gates. Run appropriate checks locally before committing. Runtime deployment health checks, migrations and persistent-storage safeguards remain required.

User-authorized exception: the manual `reset-database.yml` maintenance workflow may clear all application data after an exact `RESET DATABASE` confirmation. It must never run automatically, through the bot or through AI tools. Preserve the named volume and runtime configuration, serialize against deployments and stop the runtime before resetting. This administrative operation is separate from the normal Telegram financial confirmation flow.

Do not mark an incomplete or untested feature as implemented.

Prefer straightforward, maintainable solutions over abstractions designed for hypothetical future scale.
