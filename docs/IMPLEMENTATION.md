# Implementation decisions and verification

## Phase 0 — Foundation

Verified on 2026-11-28. Phase 0 acceptance criteria passed locally:

- Locked dependency synchronization succeeded with Python 3.12.
- Ruff lint, Ruff formatting verification, strict mypy and all 23 automated tests passed.
- A live test of `zai-glm-5-3-flash` with the user's Mistral account passed. The SDK
  received a native function call, strict argument validation succeeded, and a second
  request returned the synthetic tool result. No financial records were sent or created.
- GitHub CI is configured but has not been published or run in this session.

The verification used uv 0.9.13, Python 3.12.12, mistralai 2.10.1, APScheduler 3.11.3,
SQLAlchemy 2.1.9 and Pydantic 2.14.4. Phase 1 adds SQLAlchemy's required asyncio extra
(greenlet). Exact transitive versions are in `uv.lock`.
The Mistral dependency requires the SDK 2.10 interface used by the smoke test.
APScheduler is constrained below 4 to avoid mixing incompatible scheduler APIs.

### Decisions

- The technical specification takes precedence over the business idea document.
- Per the user's approved plan, local checks and phase-specific acceptance criteria
  gate development phases. A hosted CI run is required before production deployment,
  rather than before completing each development phase.
- Settings are loaded explicitly, never during package import. The smoke test has a
  smaller settings model so it does not require Telegram credentials. Environment
  variables take precedence over local `.env`; no credentials are committed.
- Specification constants (EUR, financial timezone, history window, exclusion threshold,
  expiry and schedule hours) are validated rather than silently accepting financial
  behavior outside the approved specification. The model identifier is configurable.
- The foundation entry point validates configuration only. Polling, AI orchestration,
  scheduler execution and deployment are not represented as implemented.
- Logs contain allowlisted events and restricted metadata only. Arbitrary dependency
  log messages, tracebacks, API response bodies and conversation text are not rendered.
- Automated API tests exercise the real SDK against an HTTP mock transport. A socket
  guard blocks external connections; loopback remains available for Windows asyncio's
  internal wakeup sockets. Temporary test files stay in ignored `.pytest-tmp`.
- The live smoke command has an overall timeout, disables SDK retries and uses only one
  allowlisted synthetic lookup. It is separate from production AI orchestration and CI.

## Phase 1 — Financial core

Implemented after the Phase 0 gate above. Acceptance verified on 2026-11-28 with
115 passing offline tests, Ruff lint/format checks, strict mypy and locked dependency
synchronization. GitHub CI has not been run remotely.

### Financial and persistence decisions

- Pure immutable domain records contain integer EUR cents, supported types/categories,
  effective dates and explicit savings authorization. SQLite integer range is validated
  for individual amounts and aggregate balances; no silent overflow or money rounding.
- Numeric money parsing accepts an extracted decimal number, not arbitrary natural
  language. Currency labels never trigger conversion. Parsing `$30` from a message
  into the normalized number `30` belongs to the later AI adapter.
- Full replay orders by effective date and stable ID. New records sort after existing
  same-day records, in batch order. All historical intermediate balances are checked.
  Replay reports authorization increases as data so preparation can disclose them.
- Closing keys identify the month being closed. Opening/closing savings describe the
  amounts immediately before/after its transfer, not savings at the start of the month.
  `closed_at` is the UTC instant of the following month's local midnight; `updated_at`
  records recomputation. Closing includes empty months and never changes total wealth.
- The seven specified tables are frozen in the initial Alembic migration. Database
  constraints enforce financial row validity and uniqueness for source updates and job
  periods. Confirmed transaction IDs use SQLite AUTOINCREMENT and are never reused.
- Database access uses aiosqlite and SQLAlchemy async sessions. Explicit SQLite BEGIN
  semantics make rollback include DDL and financial writes. Financial units of work use
  BEGIN IMMEDIATE plus one shared process-level asyncio lock. SQLite waits at most five
  seconds for competing writers; a failure rolls back the entire operation.
- The database checks its Alembic revision before the first application transaction.
  Schema creation is explicit. The initial downgrade refuses to drop financial history;
  there is no backup/restore feature or automatic database rollback.
- Confirmed transactions are authoritative. Balances are replay results; closing rows
  are derived and updated only when changed. No independently mutable balance table is
  introduced. Tracking metadata initializes once; repeated reconstruction is idempotent.

### Internal service contracts

- `MutationBatch` is strict validated JSON with create/update/delete operations, immutable
  drafts and original transaction versions. Each batch is homogeneous; compatible
  creates, updates or deletes can contain multiple records. Transport orchestration is
  deferred to Phase 2; mixed-operation message handling is not claimed as implemented.
- `FinancialService.prepare` simulates the confirmed ledger and persists one independent
  pending operation. Source update deduplication and pending creation are atomic. Pending
  income cannot fund another operation. Expiry is 24 hours from original preparation.
- `confirm` is an internal trusted integration seam, with no Telegram/AI route yet. The
  future Telegram adapter must authenticate chat and sender and call it only from inline
  callbacks. AI tools must only prepare operations. No current entry point commits user
  financial changes.
- Confirmation checks status, expiry, operation version and original transaction versions
  under the write lock. Changed financial effects increment the pending version and
  require a refreshed confirmation, even if the earlier click authorized savings.
  Insufficient funds or conflicting edits leave the ledger unchanged.
- Funding previews identify existing transactions by ID and new records by batch index,
  keeping allocated future IDs out of the consent contract. All increased savings use,
  including increases on other historical records, must be disclosed and authorized.
- Ledger changes, increased authorizations, derived closings, financial revision and
  confirmed status commit atomically. Authorization changes increment affected record
  versions. Repeated confirmations return the recorded outcome without another mutation.
- Cancellation and expiry have no financial effect and clear matching active edit context.
  Expiry is enforced when an operation is acted upon; background expiry, editing UI and
  keyboard management remain Phase 2 work.

### Acceptance evidence

Tests cover zero initialization and restart preservation, available-first funding,
explicit savings use, all-or-nothing batches, independent pending operations, technical
update deduplication, duplicate callbacks, stale confirmation refresh, source record
version conflicts, and rollback after a failure following ledger writes.

Replay tests cover backdated creation/update/deletion, historical insufficiency, increased
savings authorizations, stable same-day ordering, leap days, year boundaries, inactive
months, zero transfers, and concurrent closing/confirmation. SQLite integration tests
verify all four PRAGMAs, model/migration agreement, SQL constraint enforcement, UTC closing
timestamps across DST, non-reused IDs, migration preservation and rejection of unmigrated
databases. Import-boundary tests guard the domain/application separation.

These exercise the financial backend portions of AT-01–AT-13, AT-27–AT-30 and AT-34.
They do not certify the corresponding Telegram presentation or end-to-end workflows.
Forecast threshold validation is tested, but user toggles and forecast calculations
remain later-phase work. No scheduler, Telegram polling or production deployment runs.

## Phase 2 — Telegram and pending workflow

Verified locally on 2026-11-28: 177 offline tests, Ruff lint and formatting checks,
strict mypy, and locked dependency synchronization pass. Telegram tests use aiogram's
real dispatcher with a recording mock API session and real temporary SQLite databases.
No live Telegram messages, polling session, GitHub push or deployment were performed.

### Implemented behavior

- Authorization runs at the update boundary. Both private chat ID and sender ID must
  equal the configured owner. Unauthorized groups, senders, callbacks, inline callbacks,
  inaccessible messages and unsupported update types are ignored before persistence.
- `/start`, `/balance`, `/today`, `/week`, `/month` and `/help` bypass AI. Read commands
  use one consistent backend snapshot; command aggregates include every confirmed
  expense, including expenses excluded from future forecasting. `/start` never resets data.
- Plain-text templates support English and Montenegrin/Serbian Latin with English
  fallback. Persisted preferred language governs replies/buttons; `DEFAULT_LANGUAGE`
  initializes new tracking metadata. Detecting language from natural text is Phase 3.
- Backend-prepared create/update/delete batches show all relevant records, before/after
  values, totals, per-expense funding, increased savings authorizations and expiry.
  Historical authorization increases identify affected expense descriptions/dates too.
- Long confirmations are split without dropping content or breaking Unicode. Every
  part identifies its operation/version; the final message alone carries the keyboard
  for the entire batch. Descriptions are quoted; HTML parsing is disabled.
- Explicit savings authorization has its own callback action and visible button label.
  A normal confirmation cannot authorize disclosed savings use. The backend revalidates
  the ledger and funding under the financial write lock before any commit.
- Edit persists a selected operation. Strict `DraftPatch` arguments support backend
  revisions, revalidation and version increments, preserving original expiry. Old buttons
  cannot commit a revised proposal. Invalid revisions leave the proposal and ledger intact.
- Forecast exclusion mechanics are implemented here because the Phase 2 confirmation
  workflow requires their buttons. They are per-expense, off by default, available only
  above 15000 cents, and cleared if an edit lowers an expense to the threshold or below.
  Patch inputs cannot set exclusion; only its dedicated user callback can toggle it.
- Cancellation, confirmation and expiry clear only matching active edit context. All
  pending operations remain independent. Callback queries are acknowledged promptly,
  including duplicate and malformed authorized callbacks.
- Authorized user text and assistant replies/outcomes are persisted. Callback payloads
  are not fabricated into conversational user messages. Read-only/text updates are
  deduplicated when recorded; callback processing is recorded after its idempotent state
  transition. Cancelled handlers leave callbacks retryable. Sending messages after an
  ambiguous delivery failure cannot promise exactly-once delivery.

### Presentation binding and migration

- Revision `0002` adds nullable `pending_operations.presented_version` via ADD COLUMN.
  It preserves the original migration, confirmed rows, IDs and pending payloads. There
  is no financial-table rebuild. Downgrade is refused to preserve authorization metadata.
- Publication first sends review text without buttons, durably binds its message ID,
  edits in the keyboard, then records the successfully presented version. Callback
  commits check the binding and presented version again inside the financial transaction.
  Forging a newer version number cannot authorize an undisplayed revision.
- Changed financial effects increment the operation version and require another click.
  A failed refresh delivery cannot commit the new version. Terminal transitions reset
  the presentation marker; successful keyboard cleanup records their final presentation.
- Startup restores unpresented bound confirmations and removes outstanding terminal
  keyboards. Completed cleanup is persisted, so restarts do not repeatedly process old
  success messages. A 60-second housekeeping loop retries safe message edits and expires
  overdue proposals. Every operation action also enforces its exact 24-hour deadline.
- No financial DB transaction or financial write lock spans Telegram API calls. Failed
  terminal-message delivery leaves committed finances intact; retrying cannot duplicate
  the financial mutation. Metadata-only logs suppress raw Telegram errors and payloads.

### Runtime and phase boundary

The entry point validates settings, verifies migrations, reconstructs financial state,
recovers pending UI, registers commands, and starts one aiogram dispatcher plus expiry
housekeeping. It never initializes a production Mistral client. Command registration
and safe message edits have bounded transient retries. On polling shutdown aiogram has
20 seconds to drain handlers; housekeeping is cancelled and awaited, then Telegram and
database resources are closed. The aiogram minimum is pinned to 3.34 for that drain API.

Tests cover command routing, private-chat/sender authorization, batches, savings labels,
historical authorization disclosure, stale/unpresented/forged callbacks, message binding,
duplicate updates/clicks, revision rollback, independent expiry, persistent edit context,
Unicode limits, localization, transient delivery failure, startup recovery, additive
migration preservation and runtime cleanup. These verify Phase 2's backend-prepared
confirmation acceptance criterion without live external services.

Natural-language creation, interpreting edit text, tool orchestration and automatic
language detection remain Phase 3. No manual financial-entry commands or replacement
parsers were introduced. Scheduled finance/report/reminder jobs are Phase 4; purchase
forecasts and comparisons are Phase 5. Production image delivery and health verification
remain Phase 6. Phase 2 does not certify those later acceptance scenarios.

## Phase 3 — Native AI orchestration

Verified locally on 2026-11-28: 230 offline tests, Ruff lint/format checks, strict mypy,
and locked dependency synchronization pass. The full agent also passed a live synthetic
Mistral check: a “$30 groceries” message prepared a 3000-cent EUR expense in an isolated
temporary database while confirmed balances stayed unchanged. No Telegram messages or
production financial records were used in that check. Hosted CI has not been run.

### Interfaces and orchestration

- The official Mistral SDK runs native function calls. The configured model ID is passed
  on every completion; the target's `low` reasoning effort is used. SDK automatic retries
  are disabled so the application controls the complete request budget.
- Seven implemented tools are advertised: prepare transactions, search, prepare update,
  prepare delete, revise pending operation, get balance and financial summary. Input
  JSON Schema comes from strict Pydantic models. Unknown tools/fields, invalid enums,
  booleans/floats as integer cents, malformed dates and excessive query bounds are rejected.
  No commit, savings-consent, arbitrary SQL, Python, shell or filesystem tools exist.
- Query bounds are 1–100 search rows and offsets 0–10000. Sorting uses an explicit
  date/amount/creation-time allowlist and stable ID tie-break. Description matching is
  parameterized literal substring search, including escaping SQL wildcard characters.
  Exact-ID filtering supports precise references without scanning pages.
- Backend summaries aggregate all matching confirmed records independently of search
  pagination. Outputs include income, expenses, net savings, count, excluded expenses,
  categories, typed group totals, Decimal daily averages and savings rate. Filtered totals
  are labelled. Averages use inclusive elapsed calendar days in the requested range;
  future range tails do not inflate the denominator. Zero-income savings rate is null.
- `MessageInterpreter.respond` is the transport-independent bot integration port. The
  agent returns either reply text or a persisted operation ID. Telegram still renders all
  mutation confirmations and success messages, suppressing model-written proposal text.

### Context, receipts and atomic proposals

- Requests contain the baseline system instructions, frozen local request time,
  Europe/Podgorica, EUR, preferred language, exactly the last 15 preceding conversational
  messages plus the current message, and selected edit context. No implicit ledger dump
  is sent. Tool-call exchanges remain inside the active request and are not persisted
  as conversational messages. All actual user/assistant conversational text is retained.
- Revision `0003` adds nullable `chat_messages.source_update_id` with a unique index and
  `processed_updates.operation_id`. Existing rows and financial tables are preserved.
  Alembic accepts an explicit programmatic database URL override, allowing synthetic
  verification to ignore any production DATABASE_URL in the environment.
- Incoming AI messages are recorded once before network activity. Failed/cancelled
  requests remain retryable without duplicating the user's history row. Final pending
  creation/revision and the update-to-operation receipt are persisted atomically.
  Duplicate completed requests reuse their receipt without another model call.
- Mutation tools validate and stage proposals in request-local memory; their result
  explicitly reports `staged` and `persisted: false`. After a valid complete proposal
  reply, one backend transaction simulates the full batch and persists one pending
  operation. A timeout, API failure, clarification or incomplete batch cannot leave a
  partially prepared subset. Pending records still have no financial effect.
- Compatible create/update/delete calls in one message share one atomic batch. `Change`
  now has an optional per-item operation type; older payloads default to their original
  batch type. Mixed batches use the existing update container type, preserving the
  database enum and the stable insertion order of new records.
- Updates/deletions must reference records actually returned by search in the current
  request. The backend retains their observed versions and rejects concurrent changes
  at final preparation. The prompt requires clarification for ambiguous matches rather
  than silently selecting a record; explicit latest/last-N/all selections are supported.
- Pending revisions retain original targets, versions, expiry and user-selected forecast
  exclusions when eligible. AI patch schemas cannot set exclusion or savings permission.
  The same pure revision helper is used by the pending service and AI staging. Revising
  an expired, concurrently changed or unselected operation fails safely.
- Detected language is validated as a language code and persisted with the successful
  request and its user message. Natural replies follow it; deterministic templates keep
  the English/Montenegrin-Serbian scope and English fallback described in the specification.

### Budgets, formatting and reliability

- The default overall request deadline is 30 seconds, including tools and retries. At
  most five native tool rounds execute. The request shares at most two transient retries
  for transport errors and allowlisted HTTP statuses; authentication errors are not retried.
  Reused native call IDs return cached tool results and cannot duplicate staged records.
- Normal tool-capable turns use native chat formatting. A nonconforming final response
  gets one separate, tools-disabled JSON formatting turn; Pydantic validates the result.
  This was required by the live test: combining JSON-only mode with native tool selection
  caused the model to skip its function call. The guard rejected those attempts before
  any pending expense was saved. The corrected protocol passed the synthetic live check.
- Financial answers must reference successful current-request read-tool IDs. This proves
  authoritative retrieval occurred; it does not formally verify every word generated by
  the model. Financial calculations, validation and confirmations remain backend-owned.
- A malformed mutation after earlier staged changes aborts the whole batch. Invalid
  arguments before any staged mutation can be corrected within the remaining tool budget.
  This prevents a correction attempt from silently retaining only part of a user message.
- Natural-language requests have a separate serialization lock. No financial lock or DB
  write transaction spans a Mistral request; commands and callback handling continue while
  the model waits. Startup creates the SDK client without testing remote availability;
  shutdown closes both owned SDK HTTP clients as well as Telegram and SQLite resources.
- Logs record event metadata, class and latency only. They never include raw model replies,
  tool arguments, full conversations, tokens or SDK response bodies. The optional verifier
  prints only pass/fail and fixed backend protocol diagnostics, then removes its temporary DB.

### Acceptance evidence and phase boundary

Tests exercise natural creation followed by Telegram confirmation, mixed atomic changes,
search-before-edit/delete, active pending editing through Telegram, stale/undisplayed
keyboards, language persistence, exact context limits, read evidence, complete aggregates,
literal search, strict schemas, duplicate updates/calls, cancellation, transient/permanent
failure, failed final formatting and concurrent record changes. Commands and buttons are
tested while the model is blocked. Legacy pending payloads/history survive the additive
migration. A programmatic verification URL cannot accidentally open the environment DB.

These cover the Phase 3 creation/edit/delete/Q&A criterion and applicable AI portions of
AT-06/07, AT-22, AT-25/26 and AT-30–34. NLP interpretation is model-driven and confirmations
remain the final user review; the synthetic live test is not a certification of every
language or phrasing. Comparison, affordability and insight tools are not advertised until
their deterministic Phase 5 implementations exist. Scheduled finance jobs remain Phase 4.

The migration reads old records, but new mixed-operation payloads require the new code.
Future deployment rollback must account for payload compatibility as well as SQL schema
compatibility; blindly restarting an older image is not promised.

## Phase 4 — Automation

Verified on 2026-11-28 with 251 offline tests, Ruff lint/format checks and strict mypy.
APScheduler 3.x registers one coroutine instance per job in Europe/Podgorica: closing
on the first at 00:00, monthly report at 09:00, Sunday weekly report at 18:00 and daily
reminder at 21:00. Named `sun`, ZoneInfo, coalescing and a 60-second dispatch/misfire grace
avoid weekday ambiguity and stale nonweekly notifications. Scheduling has no AI dependency.

Revision `0004` adds nullable deterministic notification payloads and a delivery cursor
to `scheduled_jobs`. Execution and notification timestamps remain separate. Financial
closing reconstruction and execution preparation use the financial lock/transaction;
Telegram delivery happens afterward. Retries never repeat a savings transfer. Successful
chunks advance the durable cursor; a crash after acceptance but before recording progress
can still duplicate a Telegram message, as acknowledged by the specification.

Startup reconstructs every past financial boundary, skips old weekly backlog, and
recovers only the latest due weekly report. Repeated restarts do not drain older reports.
Missed daily reminders, monthly reports and closing notifications are not replayed.
Current-month closing includes zero transfers. A confirmed expense for today's effective
date suppresses the reminder; pending expenses, income and other dates do not.

Scheduled reports use shared English/Montenegrin-Serbian templates and backend aggregates,
including category totals, actual net savings, undefined zero-income savings rate,
closing savings and largest expenses/categories. Normal weekly reports use confirmation
timestamps at the Sunday cutoff; recovered reports use current known records and are
labelled recovered/recomputed. Prior-period comparisons use current versions of records
and are labelled accordingly; the ledger has no historical version archive. No reports
for cutoffs preceding tracking are delivered. Notifications enter conversation history
through the existing Telegram sender. Scheduler tasks are cancelled/awaited before clients
and SQLite close.

Tests cover normal/idempotent/zero closings, failed delivery, partial chunk retry,
reminder eligibility, missed-boundary reconstruction without notifications, latest-week
recovery, before-tracking suppression, cutoff filtering, prior-week metrics, saved language,
ISO year boundaries, DST cron offsets, runtime shutdown and additive migration preservation.
Phase 4's acceptance gate passed before Phase 5 implementation began.

## Phase 5 — Intelligence

Verified on 2026-11-28 with 280 offline tests, Ruff lint/format checks and strict mypy.
The Phase 4 gate passed before work on this phase. The complete suite uses mocked external
APIs and temporary SQLite databases; no Telegram messages or production records were used.

### Deterministic forecasts and confirmed exclusions

`IntelligenceService` takes a consistent ledger/balance/closing snapshot under the same
financial lock used by confirmations and automatic closing. Pure forecasting and insight
functions have no transport or AI dependencies. They read confirmed records only and save
neither goals nor projected transactions. Historical corrections are replayed before
forecasting, so there is no stale cached savings balance or historical pace.

Forecasts select the last three completed calendar months at or after the first eligible
tracking month. As specified, tracking beginning after day one excludes that initial
partial month; complete inactive months count as zero. Tracking dates are interpreted in
Europe/Podgorica. One or two eligible months set `limited_history`; zero months with an
unfunded target return `insufficient_history`. Current-month activity changes balances but
does not enter the historical pace. Current accumulated savings alone fund the target;
available everyday money is never projected toward it. Savings covering the target return
`affordable_now` even without eligible history or positive pace.

Monthly adjusted savings equal confirmed income minus actual expenses plus explicitly
excluded expenses. A remaining gap with nonpositive pace returns `nonpositive_pace` and
no date. Positive pace produces a Decimal duration and an exact integer ceiling for future
monthly closings, avoiding an extra closing caused by rounded repeating decimals. The next
closing is next month's first day, including when today's closing has already happened.
Estimates beyond Python's supported calendar return a null date plus `date_out_of_range`.
Every result states the historical-pace assumption and lack of guarantee.

Existing versioned inline toggles remain the sole way to select exclusion: strictly above
15000 cents, default off, cleared when revised to 15000 or below. The Phase 5 integration
test confirms a €600 exclusion through mocked Telegram, proves pending selections do not
affect forecasts, and verifies the committed expense remains in actual balances/reports.

### Comparisons, observations and AI tools

Strict input contracts validate ascending date ranges, positive integer purchase prices
and unknown fields. `compare_periods` returns both periods' confirmed totals, category
differences, absolute and percentage changes, and tracking coverage. Percentages are null
for a zero baseline; negative baselines follow the specified difference/baseline formula.
Period lengths are identified, allowing natural-language answers to label unequal spans.

Insights are typed numerical facts with periods and supporting metrics: largest expense
(stable ID and tie count), category leaders (all ties and shares), changed category totals,
changed actual net savings, and highest-spending completed months. Comparisons require
both ranges to be tracked through their end and either equal day counts or equal counts
of whole calendar months. This permits October/November while suppressing unsupported
partial, future, unequal and pre-tracking comparisons. Highest-month observations require
at least two fully tracked completed months and retain ties; current/partial months are
excluded. Empty records produce no fabricated patterns or anomaly thresholds.

The three read-only native Mistral tools now complete the specified ten-tool registry:
`compare_periods`, `estimate_purchase_affordability`, and `get_spending_insights`.
Results include EUR units, structured periods and precise Decimal values serialized as
strings. Successful calls register request-local evidence; none creates a pending mutation.
The prompt explains limited history, savings-only forecasts, partial coverage, equivalent
elapsed comparisons and supported observations. Help text reflects available features.

Weekly/monthly templates include supported category and net savings changes without AI.
Normal weekly insight inputs use the same confirmation cutoffs as report totals and prior
week comparisons; recovered reports use current known records and retain their label.
Largest expense/category facts already in the report are not repeated as observations.

### Acceptance evidence

Tests cover the specification's €600/€150/€250 example (1.8 months, two future closings),
one/two-month fallback, initial partial tracking, empty months, the three-month window,
current available-money exclusion, funded targets without history, nonpositive pace,
forecast exclusions versus actual reports, integer ceilings and year/calendar bounds.
They verify exact zero/negative baseline changes, category/expense/month ties, insufficient
coverage suppression, native SDK read evidence without financial mutations, historical
correction replay, and scheduled observation totals/cutoffs. An additional concurrent
closing/confirmation test proves boundary effects refresh the pending confirmation and
financial replay remains idempotent. Together with prior threshold/button tests, these
cover AT-14–18 and AT-36 and the Phase 5 confirmed-record grounding criterion. Phase 4
also covers AT-10/11, AT-19/20, the job portion of AT-22, AT-24 and AT-29.

## Phase 6 — Production delivery implementation

The initial implementation below is retained as history. Its custom direct-Docker release
deployment was replaced by the existing rootless VPS helper; see the correction at the end
of this document and [the current deployment guide](DEPLOYMENT.md).

The user authorized this phase and supplied a VPS workflow example on 2026-11-28.
Implementation follows that example's GHCR/SSH/rsync/protected-environment approach.
The explicit request to provision runtime secrets through GitHub's `production`
environment overrides the earlier VPS-only secret-provisioning default; the technical
specification now records that change. No financial business rules changed.

### Implementation plan and decisions

1. Package locked runtime dependencies and the application in a non-root image, with
   a persistent writable data mount, read-only root and meaningful local health probe.
2. Make the deploy script serialize server work, validate/pull before stopping the old
   poller, migrate the same persistent SQLite volume, and verify replacement health.
3. Add conservative rollback with no database downgrade: old code must explicitly
   recognize the data contract, current schema and stored payloads before restarting.
4. Gate image build/smoke/publish/deploy on the same commit's CI quality job; use exact
   SHA plus registry digest and strict SSH, with production secrets only in deployment.
5. Test failure paths, secret handling and runtime lifecycle, document VPS/environment
   setup, then leave actual container/VPS acceptance pending until those checks run.

Docker uses digest-pinned Python 3.12.12 and uv 0.9.13 images and the existing lockfile.
Runtime UID/GID 10001 owns `/data`; Compose fixes `finance-assistant-data` independently
of release directory or project location. No public port, additional service, backup,
financial adjustment or volume deletion was added. The build context is allowlisted to
runtime sources/metadata and excludes credentials and financial files. The image smoke
test mounts synthetic test code read-only at execution time rather than packaging tests.

Readiness is registered with aiogram's startup observer after recovery/scheduler/command
initialization. A separate event-loop task atomically updates a local marker every ten
seconds; probes reject an unready, missing, invalid or older-than-45-second marker.
Shutdown removes readiness and cancels/awaits the heartbeat before other clients close.
Mistral availability is deliberately absent from the probe, preserving deterministic
operation during AI outages. Production uses a temporary filesystem for the marker.

Each deployment uploads a protected `SHA-run-attempt` bundle under
`/srv/apps/personal-finance-assistant/releases`. A server `flock` covers login, preflight,
stop, migration, start, bounded health polling and rollback. `current.release` is replaced
atomically only after successful health. Rollback uses the previous bundle's exact Compose
and environment; it must stop the replacement first and pass the old image's read-only
schema/payload/data-contract check. A failed rollback is stopped; the workflow still fails
after a successful rollback. There is no destructive migration/downgrade/restore mechanism.

The existing CI job calls a reusable deployment workflow only after tests pass for a push
to main. The build job checks out that same SHA, builds a Linux amd64 image, runs its
network-disabled container smoke test, then publishes that exact image. Production deploy
uses its digest-qualified SHA tag. GitHub and VPS locks serialize deployments. The pipeline
uses pinned Actions, scoped permissions, strict known-host validation and ephemeral GHCR
credentials; it never synchronizes with deletion enabled. Temporary secret files are
removed on the runner, while protected release environments remain on the VPS for rollback.
The reference workflow moved outside `.github/workflows` to avoid deploying the other app.

The VPS helper from the example was not supplied, so the repository owns the complete
script instead of assuming that helper handles migrations or supports this application.
The [deployment guide](DEPLOYMENT.md) documents exact secrets, optional compatible variable
names, Compose 2.30+ raw environment behavior, amd64 target and one-time VPS permissions.

### Verification and remaining acceptance

Local automated coverage includes real SQLite compatibility/payload rejection, unchanged
financial records during preflight, runtime readiness/failure/shutdown, malformed/stale
markers, and raw secret preservation without shell or Compose interpolation. Tests execute
the actual Bash deploy/upload scripts with mocked Docker/SSH/rsync to cover lock, pull,
configuration, migration, startup, health and rollback failures, immutable-reference
rejection, protected upload cleanup, first-deployment refusal of unmanaged containers,
and release-record ordering. No production data or live Telegram/Mistral APIs are used.

Local full-suite result: **314 tests passed**, plus locked offline dependency sync,
Ruff lint/format, strict mypy (54 application files), Bash syntax, ShellCheck 0.11.0,
Actionlint 1.7.7 and Docker Compose 2.30.3 configuration validation.

Docker Engine is not installed in this workspace. The committed CI image smoke check
therefore still needs to run: it tests non-root execution, real image migrations,
financial/pending/chat preservation across replacement, readiness with networking disabled,
and graceful SIGTERM exit. No GitHub push, hosted CI run, GHCR publication or VPS deployment
has been performed. Phase 6 is **implemented with production acceptance pending**; do not
mark AT-23/AT-37 complete until the image smoke test and healthy VPS deployment pass.

### First hosted CI correction

Run `46171163754` passed dependency installation, lint, formatting and type checks, then
reported 143 passing tests and 171 fixture-setup errors. Pytest tried to create the configured
`.cache/pytest` base without creating its missing `.cache` parent on the fresh Linux runner.
The existing local cache had masked this setup dependency. Test storage now uses the
ignored, repository-root `.pytest-tmp` directory, whose parent exists on every checkout.
This fixes both CI and fresh local checkouts without an extra workflow-only setup step.
Verification uses a fresh copy of tracked working-tree files with no `.cache` directory.
All 314 tests passed in that fresh copy; Ruff lint/format, strict mypy and Actionlint
also passed locally. The correction has not yet been pushed or verified in a new hosted run.

### Existing rootless VPS helper correction

The user supplied `/home/deploy/bin/deploy-app`, which explicitly selects
`unix:///run/user/<deployment-user-id>/docker.sock`. This confirmed the deployment mismatch:
the original adapter targeted the rootful `/var/run/docker.sock`. Adding Docker-group
permissions or starting another daemon was not required by the working Wardrobe setup.

The production workflow now uploads `compose.yaml`, `.env` and its adapter to
`/srv/apps/personal-finance-assistant`, logs into GHCR using the deployment user's normal
configuration, and invokes the same existing helper as Wardrobe with app name
`personal-finance-assistant`. The environment carries IMAGE_TAG plus digest-pinned
APP_IMAGE. SSH validation, tested-commit gating, image smoke tests and secret cleanup remain.
The workflow no longer creates/overrides DOCKER_CONFIG or manages custom release bundles.

The reviewed helper performs config/pull/up and preserves volumes on down, but has no
migration hook or bounded health verification. Container startup therefore acquires an
exclusive per-database runtime lock, checks persisted data-contract compatibility, runs
Alembic and validates payload compatibility before polling. It holds the lock through
runtime shutdown. Unknown schema/contract or migration errors prevent the bot from starting;
no financial data is reset. An app-settings contract marker guards future same-schema
rollbacks. No new financial business rules or migration schema changes were introduced.

The adapter verifies the exact image's health after the helper returns, records only a
healthy release, and stops only a newly created failed candidate through the helper's
volume-preserving down action. Unchanged previous containers survive preflight/pull errors.
Blind automatic rollback was removed; schema/contract checks prevent incompatible startup.
Compose fixes the project/volume names independently of the helper's working directory.

Tests cover the rootless helper interface, original Docker configuration preservation,
protected root-layout upload, SHA/digest image settings, candidate-only failure cleanup,
fresh/legacy/idempotent startup migrations, runtime lock exclusion/release, migration
failure before polling, and refusal of incompatible contract/schema. The updated Docker
smoke test now runs through the migration-aware entrypoint. Real VPS acceptance remains
pending the next pushed commit's successful deployment.

Verification of this correction: **318 tests passed** locally, including the full suite,
Ruff lint/format and strict mypy. ShellCheck/Actionlint and Compose helper-layout validation
also pass. The updated container image/VPS acceptance still requires the next hosted run.

### Build-and-deploy-only workflow policy

Per the user's explicit request, hosted quality checks are removed entirely: no Ruff,
mypy, pytest, shell lint or image smoke test runs in GitHub Actions. The main-push caller
now immediately invokes build → GHCR publication → rootless helper deployment, pinned to
the pushed SHA/digest. Pull requests do not trigger this deployment workflow. Local
tests/checks and the optional container smoke command remain available. AGENTS.md and
the specification now record this policy so future changes do not reintroduce the gate.
Runtime health verification, startup migrations, locking and SQLite volume protection
remain in place. The EXIT-handler annotation covers the older ShellCheck SC2317 false
positive as well as SC2329 for local tooling. Workflow changes were checked with Actionlint
and git diff checks; the unchanged application test suite was not rerun for this policy edit.

### Natural-language runtime diagnosis and model settings

The user requested a documentation check, high reasoning and temperature 0.6 after the
deployed bot returned the generic AI-unavailable message. Mistral's official
[model page](https://docs.mistral.ai/models/zai-glm-5-3-flash),
[reasoning documentation](https://docs.mistral.ai/inference/conversations/reasoning) and
[chat API](https://docs.mistral.ai/api/endpoint/chat) confirm the model ID and parameters.
The model ID was already correct. Client and smoke requests now explicitly use high
reasoning and 0.6 temperature, with validated settings and the same values in deployment
environment generation. The 30-second overall deadline and financial invariants remain.

A live synthetic probe reproduced AIProtocolError when a JSON financial answer omitted
valid native read-call evidence IDs. Previously only malformed JSON got a formatting
repair; well-formed but incorrectly grounded JSON immediately failed. The single bounded,
tools-disabled repair now also handles invalid/missing evidence references. Financial
answers must still pass the original evidence guard afterward, and neither repair nor
the model can commit financial mutations. Prompts distinguish current-message mutation
requests from old pending proposals and use help for greetings/nonfinancial explanations.

Provider failures now retain the original safe exception class and HTTP status in metadata
logs instead of masking every API failure as AIUnavailableError. Telegram shows a fixed
localized HTTP-status message, allowing diagnosis without VPS shell access. No SDK bodies,
keys, model payloads or financial conversation text are logged or displayed as diagnostics.
The earlier VPS failure cannot be proven from local checks without VPS error metadata.

Live verification used only the ignored local API key and temporary synthetic SQLite,
with mocked Telegram and no production records/messages: the EUR expense verifier passed;
then greetings, salary preparation, balance Q&A and affordability Q&A all passed through
the full conversational path. Queries created no extra pending mutations, and confirmed
balances remained unchanged. Local mocked regressions cover evidence repair/rejection,
HTTP 400/401/403/429/503 metadata, retry bounds, parameter forwarding and secret redaction.
Hosted quality/test steps remain disabled as requested.

Final local verification: **329 tests passed**, Ruff lint/format and strict Linux-target
mypy passed, and the deployment workflow still validates with Actionlint. No production
deployment or production-key verification was performed by these checks.

### Telegram reply formatting

AI replies previously passed Markdown directly to `send_message(parse_mode=None)`, so
Telegram displayed `**` and `##` literally. The bot boundary now parses only AI reply
text with locked `markdown-it-py` and emits plain visible text plus explicit Telegram
MessageEntity objects. Headings render bold; strong/emphasis/strikethrough, ordered and
unordered lists, inline/fenced code and HTTP(S) links are supported. Raw HTML is disabled
and remains literal text; malformed Markdown degrades to readable literal text.

The implementation follows [Telegram entities](https://core.telegram.org/api/entities):
offsets/lengths count UTF-16 units, long replies clip entities per message, and entity
spans omit trailing whitespace without removing visible content. Surrounding styles and
links are split around code spans to avoid invalid Telegram nesting. Duplicate styles
are removed. Unsupported/malformed link destinations never become active text links.

Only the natural-language reply path enables this renderer. Commands, scheduled reports,
confirmation descriptions and edit keyboards keep their existing literal text behavior.
Conversation history stores the visible sent text. No financial calculations, persistence
schema, confirmation authorization or CI workflow policy changed.

Mocked tests verify native formatting, emoji/diacritic offsets, long styled/code chunks,
literal HTML and invalid links, Markdown amounts, visible history, and unchanged financial
confirmation text/buttons. No live Telegram messages or financial records were used.

Verification: **344 tests passed**, Ruff lint/format and strict Linux-target mypy passed;
the updated dependency lock also synced successfully offline. Deployment remains pending
the next pushed commit; hosted quality gates remain disabled.

### Manually dispatched administrative reset

At the user's request, `reset-database.yml` allows an operator without interactive VPS
access to clear dummy application data using the existing production SSH credentials.
It requires main and the exact `RESET DATABASE` input, with no automatic triggers, new
secrets, bot reset command or AI tool. Normal build/deploy workflows are unchanged.

The runner uploads only two maintenance scripts into a private run-specific app directory.
The remote script uses the reviewed Wardrobe helper's rootless Docker endpoint and
volume-preserving down action, the same Actions concurrency group and server deployment
flock, expected volume/image preflight checks, and the existing database runtime lock.
The reset container uses the already deployed immutable image as its non-root image user,
with no network and no runtime secrets. Restart uses existing Compose configuration with
pulling disabled and waits for health; failed maintenance attempts still report failure
even when a recovery restart succeeds. Uploaded code and temporary runner SSH keys are
cleaned up without removing runtime configuration or storage.

The SQLite file is retained. Instead of unlinking SQLite/WAL files, known application
tables and Alembic version state are dropped in one explicit transaction. Failure during
the reset rolls back the schema changes; unknown tables or an active runtime lock refuse
the reset. Normal startup then reruns migrations and initializes zero balances with a new
tracking date. This is logical data removal, not secure filesystem erasure. A successful
reset commit cannot be undone by a later restart failure. No backup/restore is introduced.

Real SQLite tests cover clearing every application data class, fresh migration/zero-state
initialization, transactional failure rollback, unknown-schema refusal, runtime locking
and missing-file refusal. Bash tests mock Docker, the helper, SSH and rsync to verify
stop/reset/restart ordering, rootless selection, preflight/stop/reset/restart failures,
refusal of other volume users, strict host verification and temporary-secret cleanup.
No production reset, live API request or Telegram message was performed during development.

Verification: **366 tests passed** in the complete local suite. Ruff lint/format, strict
Linux-target mypy (including the administrative Python script), Bash syntax checks,
ShellCheck, Actionlint and git diff whitespace checks passed. Infrastructure tests use
mocked Docker/SSH; a real container/VPS reset has not been executed locally.

### NaraRouter provider migration (2026-12-08)

The user requested migration from Mistral and selected `glm-5.3-flash-abliterated`.
The [NaraRouter API documentation](https://router.bynara.id/docs) specifies the
OpenAI-compatible `/v1/chat/completions` endpoint, Bearer authentication and
`reasoning_effort`. The default base URL is `https://router.bynara.id/v1`; high reasoning
and temperature 0.6 remain the selected settings.

The integration now uses the existing HTTPX dependency and small validated wire models.
The Mistral SDK and its unused transitive dependencies were removed from the locked
environment. Native tool schemas, request history, tool-call IDs and tool results remain
explicit. Only visible final content is validated as a reply; `reasoning_content` stays
in active-request tool transcripts. Empty, malformed, truncated or filtered completions
fail closed. HTTP redirects are disabled, and retries remain inside the existing overall
30-second deadline, five-round limit and shared two-retry budget. Provider errors retain
only safe HTTP status/class metadata for logs and localized Telegram messages.

The deployment workflow and raw runtime-environment writer now use `NARAROUTER_API_KEY`,
`NARAROUTER_MODEL` and optional `NARAROUTER_BASE_URL`. The production key must be added
before deploying. Old Mistral credentials are neither accepted as fallback nor uploaded.
The rootless helper, immutable images, health checks and financial volume stay unchanged.
No financial schema, data contract, ledger rule or confirmation behavior changed. Normal
startup still migrates/preserves the existing database; this migration never invokes reset.

Automated verification uses HTTP mocks, including an authenticated native-tool round trip,
reasoning preservation, malformed replies, non-JSON bodies, redirect refusal, documented
HTTP failures, bounded network retries, secret redaction, and new runtime settings. Existing
atomic batch, pending-only preparation, grounding, replay and Telegram confirmation tests
also pass against the new client. **405 tests passed** in the complete local suite; Ruff
lint/format, strict Linux-target mypy, Actionlint, Bash syntax, ShellCheck and whitespace
checks passed. The dependency lock resolved and synced offline.

Live NaraRouter verification remains pending a new local key; no production messages,
records or credentials were used in automated tests, and no VPS deployment was performed.
The explicit synthetic smoke and agent-verification commands are available after setting
the ignored local `.env`; original Mistral smoke results do not certify NaraRouter access.

### DeepSeek model selection (2026-12-08)

At the user's request, the NaraRouter default is now `deepseek-v4-pro`, replacing the
initial GLM selection. Application settings, deployment environment generation, local
`.env`, examples, current specification and mocked API fixtures use the new alias.
High reasoning, temperature 0.6 and the existing request/tool budgets are retained.
Existing GitHub `NARAROUTER_MODEL` secrets/variables still take precedence; update them
to the new alias or remove them before deployment. No database or financial rule changes
were required. Model selection does not certify account credits or free-quota eligibility.

Verification: **405 tests passed** in the complete local suite. Ruff lint/format, strict
Linux-target mypy and diff whitespace checks passed. No live API request or VPS deployment
was performed for this configuration change.

### Explicit model access/billing probes (2026-12-08)

The user requested a small script using the local `.env` key to test `auto/bynara`,
`deepseek-v4.1-flash`, `deepseek-v4-flash` and `deepseek-v4-pro`. The standalone
`python -m scripts.probe_nararouter_models` command sends one tiny synthetic completion
per alias, with no retries, a 32-token output cap and reasoning disabled. It never opens
the finance database or sends Telegram messages, and normal application configuration
is unchanged. The documented free MCP `get_balance` read provides optional before/after
account totals. Missing/invalid metadata is unknown, never zero by default. Only deltas
are printed, along with HTTP status, safe error type, token counts and any reported cost;
raw response text, API keys and exception bodies are omitted. Zero reported cost applies
only to that request, and unchanged account totals do not establish permanent free access.
Settlement timing and concurrent clients can affect account-level evidence. HTTP 402 is
reported as credits required, rather than inferred universal model pricing.

All four live probes were attempted using the local key with normal TLS verification.
They returned connection failures before any HTTP response; separate unauthenticated
certificate inspection found a certificate issued by `Whalebone / Sinkhole`, indicating
network security interception. No model-access or billing classification was established.
The script retains certificate verification and does not bypass the filter. Run it on an
authorized network where the domain is reachable to obtain provider results.

Mocked tests cover all four aliases, absent/zero/positive cost, safe HTTP failures without
retries, connection failures, malformed responses, optional MCP metadata and secret
redaction. **439 tests passed** in the complete local suite, with Ruff lint/format,
strict Linux-target mypy (including the probe/reset scripts), and diff whitespace checks
passing. The live probe remains blocked by the external network filter described above.

Follow-up verification used Windows `curl.exe` against the exact documented URL with
Bearer authentication and only `model` plus a single `Hello` user message in the JSON
body. Each of the same four aliases was attempted once. Credentials were supplied through
curl configuration on stdin, not command arguments. All four returned curl exit 60,
`SEC_E_UNTRUSTED_ROOT`, with no HTTP response. This independently reproduces the TLS
connection failure using the operator's minimal example; no model or billing verdict
can be drawn. Certificate validation remained enabled.

After the user enabled a device-wide VPN and requested another attempt, all four exact
minimal curl calls reached NaraRouter with certificate verification enabled. Results:
`auto/bynara` returned 404/not_found; `deepseek-v4.1-flash` returned 402/payment_required;
`deepseek-v4-flash` and `deepseek-v4-pro` returned 429/rate_limited. One additional minimal
diagnostic call per 429 model established that both gateway rejection messages explicitly
said insufficient credits. No completion was returned by any of these attempts.

Read-only catalog/balance queries succeeded. The three DeepSeek aliases publish positive
PAYG input/output rates, `payg_enabled=true` and `free_for_paid=false`. The account reported
zero held and available credits. These are observations about the current account/catalog,
not a guarantee about future pricing or universal free entitlements.

The probe now uses the exact minimal model/messages Hello body requested by the user;
provider defaults apply instead of the earlier explicit output/reasoning settings. It
also reads the public pricing catalog and handles the MCP response's observed `balance`
field as well as `total`. Published pricing remains distinct from request cost and account
balance deltas. No account credentials, financial data, selected application model or
production request settings were changed. Tests cover the minimal payload, observed
balance shapes and public pricing parsing without authentication or inferred entitlement.

Verification after this correction: **445 tests passed** in the complete local suite;
Ruff lint/format, strict Linux-target mypy and diff whitespace checks passed.

### Cloudflare Workers AI migration (2026-12-12)

The user selected `@cf/zai-org/glm-4.7-flash` on Cloudflare Workers AI. Current official
[OpenAI compatibility documentation](https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/)
and the [model schema](https://developers.cloudflare.com/workers-ai/models/glm-4.7-flash/sync-input.json)
were reviewed. The existing HTTPX integration now calls the account-scoped Chat Completions
endpoint on `api.cloudflare.com` using a Bearer token. A validated 32-character hexadecimal
account ID determines the URL; arbitrary endpoint overrides cannot redirect credentials.

The model's documented thinking controls replace NaraRouter's reasoning-effort setting:
`enable_thinking=true`, `clear_thinking=false`, with temperature 0.6 and
`max_completion_tokens=8192`. Native tool schemas, strict response validation, evidence
grounding, the overall 30-second deadline, five tool rounds and two shared transient
retries remain. Provider status/class metadata is safe to display/log; response bodies,
tokens and conversations are omitted. No financial service, schema, data contract or
Telegram confirmation rule changed.

Production environment generation and GitHub deployment now require `CLOUDFLARE_API_KEY`
and `CLOUDFLARE_ACCOUNT_ID`; `CLOUDFLARE_MODEL` is optional and defaults to the selected
model. The token needs Workers AI Read/Edit permissions. The existing rootless VPS helper,
health checks, migrations and named financial volume are unchanged. Old provider secrets
are not uploaded. The previously requested NaraRouter model probe remains an independent,
explicitly invoked legacy utility with its own settings, outside the production client.

Live verification used the ignored local Cloudflare credentials and synthetic inputs only.
The two-request native function-calling smoke check passed. The full agent check used a
separate temporary SQLite ledger: a $30 groceries message prepared a EUR 3000-cent expense
while confirmed balances stayed unchanged. Neither check sent Telegram messages or used
production financial records. No VPS deployment was performed.

Local verification: **450 tests passed** in the complete suite, including the migrated
finance/Telegram tests, account-ID validation, secret transfer/exclusion, Cloudflare wire
format and safe rejection of invalid responses. Ruff lint/format and strict Linux-target
mypy passed. GitHub remains build/publish/deploy only; no hosted quality gate was added.

### Cloudflare request reliability (2026-12-14)

The screenshot showed generic AI failures for bakery expenses, including fully English
requests. Synthetic live reproduction found intermittent unstructured final replies and
a failed formatting/grounding turn after staging. It also exposed old conversational
requests being included in a new batch. Cloudflare's documented schema supports parallel
tool calling; the client already disabled it, and tool execution was sequential.

At the user's request, each new natural-language request now receives an English
normalization pass first. This pass has no tools, uses a strict output schema and skips
thinking. It does not resolve dates, calculate, add missing information or reinterpret
future/hypothetical events as actual transactions. Original text remains stored unchanged
and authoritative. A deterministic literal check rejects changed/added/dropped numeric
or currency-symbol tokens, including decimal separators and signs; malformed hints are
also discarded. This is an interpretation aid, not an independent financial source.

The last 15 conversational messages are still included, as quoted reference data in the
user payload, with the current original request and English hint in a separate object.
They are not replayed as active user/assistant turns that can be mistaken for a combined
request. The prompt clarifies ordinary expense shorthand, existing EUR/today defaults,
original-language replies and serial native tool calls. Financial services, replay,
atomic batches and authenticated inline-button commitment remain unchanged.

Final formatting now uses the model's documented `json_schema` mode with required
`FinalReply` fields and thinking disabled. The bounded repair receives explicit facts
about staged proposal availability and successful read IDs; a proposal does not require
read evidence, whereas financial Q&A still does. A complete outer JSON fence can be
removed deterministically; arbitrary prose, partial JSON or invalid schemas are not
silently accepted. The normalization pass shares the existing whole-request deadline
and transient retry budget, and duplicate processed updates bypass both model stages.

Mocked regressions cover original-language/history preservation, literal-change rejection,
normalizer tool refusal, shared timeout/retry limits, confirmation-only financial effects,
fenced replies and staged-proposal repair without invented read evidence. The explicit
live verifier now checks groceries, all three screenshot phrasings and a Montenegrin
bakery phrase against temporary synthetic storage only, with an unchanged confirmed
balance required after each request. No production records or Telegram messages are used.

Verification: **466 tests passed** in the complete local suite. Ruff lint/format, strict
Linux-target mypy (including maintenance scripts), Actionlint and whitespace checks passed.
All five live synthetic expense cases passed after the final context separation: each
created exactly one expected pending expense and left confirmed balances unchanged.
No database migration, new environment secret or hosted quality gate is required.
