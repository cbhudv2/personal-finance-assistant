# Deployment

Deployment uses the same rootless Docker helper as the working Wardrobe app:

```sh
/home/deploy/bin/deploy-app personal-finance-assistant deploy
```

The helper's source was supplied and reviewed: it selects the deployment user's rootless
Docker socket, validates Compose, pulls images and runs `docker compose up -d --remove-orphans`.
Its `down` action runs `docker compose down` without deleting volumes. This repository
does not replace the helper or require access to `/var/run/docker.sock`.

## GitHub setup

Keep both `.github/workflows/ci.yml` and `.github/workflows/deploy.yml`. On a push to main,
the workflow calls the reusable deployment workflow for that exact pushed commit: build,
publish to GHCR, then deploy. There are no hosted lint, formatting, type, shell or test
checks, including image smoke tests. Run those locally before committing. Pull requests
do not start this workflow or receive production secrets.

Create the **production** environment in GitHub Settings → Environments and set:

| Secret | Value |
|---|---|
| `VPS_HOST` | VPS hostname or IPv4 address |
| `VPS_USERNAME` | Same SSH deployment account as Wardrobe; `VPS_USER` also works |
| `VPS_SSH_PRIVATE_KEY` | That account's deployment private key |
| `VPS_KNOWN_HOSTS` | Independently verified SSH host-key line |
| `TELEGRAM_BOT_TOKEN` | Finance bot's token |
| `TELEGRAM_CHAT_ID` | Your positive private Telegram chat ID, not the bot ID |
| `CLOUDFLARE_API_KEY` | Bearer API token with Workers AI Read/Edit permissions |
| `CLOUDFLARE_ACCOUNT_ID` | 32-character hexadecimal account ID for that token |

Optional: `VPS_PORT` (22 by default), `CLOUDFLARE_MODEL` (`@cf/zai-org/glm-4.7-flash` by default).
The generated environment explicitly sets `CLOUDFLARE_ENABLE_THINKING=true` and
`CLOUDFLARE_TEMPERATURE=0.6`; neither setting needs a GitHub secret.
The Wardrobe example's environment variables `VPS_HOST`/`VPS_USER` remain supported as
fallbacks; `VPS_PORT` and `CLOUDFLARE_MODEL` can also be variables. Secrets take precedence.
`GITHUB_TOKEN` is supplied automatically for GHCR publication and package-read login.
If the package existed outside this repository, grant this repository access to it.

Protect main and restrict the production environment to main. Commit/push the changes to
start deployment; re-running a failed main workflow creates another deployment attempt.
The existing SSH infrastructure secrets and Wardrobe helper are reused. For the AI
provider migration, add **CLOUDFLARE_API_KEY** and **CLOUDFLARE_ACCOUNT_ID** to the
**production** environment before pushing. Existing `MISTRAL_*` and `NARAROUTER_*`
values are ignored and are not transferred. No Docker group membership, rootful Docker service or helper
installation is needed if the same account already deploys Wardrobe successfully.

The OpenAI-compatible base URL is constructed from the validated account ID:
`https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1`.
An arbitrary base URL cannot redirect the provider token to another host.
`CLOUDFLARE_MODEL` may be a secret or variable, with the selected
`@cf/zai-org/glm-4.7-flash` alias as the default. Check account access with the explicit
synthetic `python -m app.ai.smoke` command locally after configuring the ignored `.env`.
The provider migration requires no database migration, reset or volume change.

When changing models, update any `CLOUDFLARE_MODEL` secret or variable in GitHub's
production environment too, or remove it to use the repository default. An explicit
secret/variable overrides the default during deployment.

## VPS layout and Docker endpoint

```text
/srv/apps/personal-finance-assistant/
├── .env                 # 0600: runtime settings, IMAGE_TAG and digest-pinned APP_IMAGE
├── compose.yaml         # uploaded from repository docker-compose.yml
├── deploy.sh            # rootless helper adapter and bounded health check
├── .deploy.lock
└── release.env          # last healthy immutable APP_IMAGE, recorded atomically
```

The SSH job uploads these app files to the app root, as Wardrobe does. Synchronization
does not delete destination files or touch Docker storage. Old failed `releases/` bundles
from the previous implementation are unused and do not need deletion.

The existing deployment account must be able to create/write this app directory and run
the existing helper. The upload creates the directory when its parent is writable.
Use Linux amd64, Docker Compose 2.30+ (raw env-file support), Bash, rsync, SSH and flock.
There are no HTTP ports or reverse-proxy requirements.

Both the adapter and helper select:

```sh
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"
```

The adapter leaves the account's normal `DOCKER_CONFIG` in place and logs into/out of
GHCR around the helper invocation, matching the example. The previous temporary Docker
configuration and `/var/run/docker.sock` deployment path are removed. Registry login
can print Docker's standard unencrypted-credential warning; credentials are logged out
on exit, and that warning is not a daemon-connectivity failure.

The rootless Docker daemon must already be running for that account, as it is for Wardrobe.
Do not switch Docker daemons or Docker data roots after recording financial data: named
volumes belong to a daemon and are not moved by changing `DOCKER_HOST`.

## SQLite, startup and health

Compose fixes its project name to `finance-assistant` and its named volume to
**finance-assistant-data**, mounted at `/data`. The database URL is fixed to
`sqlite+aiosqlite:////data/finance.db`. The volume retains SQLite, WAL/SHM files, pending
operations, history and job receipts across image/container replacements. The non-root
image runs as UID/GID 10001; a fresh volume inherits the image's `/data` ownership.
The root filesystem is read-only, `/tmp` is temporary, capabilities are dropped, and
Docker logs rotate at 10 MB × 3. No additional service is introduced.

The supplied helper does not have a separate migration hook, so the container command is
`python -m app.entrypoint`. Before any bot/scheduler starts, it:

1. Validates application configuration and acquires an exclusive lock beside the database.
2. Checks the stored data-contract marker before migrations, refusing an incompatible image.
3. Runs Alembic upgrade-to-head on the existing database; unknown newer revisions fail.
4. Validates persisted operation/job payloads and records its data contract.
5. Starts the existing bot runtime while holding the lock until shutdown.

Compose replaces the old fixed-name container before starting the new one. The storage
lock additionally prevents overlapping migrations/pollers against the same database.
Migration failure never starts polling. Repeat startup is idempotent and preserves
confirmed records and pending operations. Local development via `python -m app.main`
continues to require an explicit `alembic upgrade head`.

The adapter uses a server-side deployment flock, invokes the helper and verifies the
requested image's Docker health for up to 120 seconds under normal daemon response times.
Readiness starts after recovery/scheduler/command setup; an event-loop heartbeat updates
every ten seconds and expires after 45. Health has no Cloudflare Workers AI availability dependency.

Only a healthy deployment updates `release.env`. If a newly created replacement fails,
the adapter invokes the helper's volume-preserving `down` action and reports failure.
A pull/preflight failure does not stop an unchanged previous container. Failed stop is
reported explicitly. There is no blind image rollback, database downgrade or restore.
Before a manual rollback, require matching schema/data contract and payload compatibility;
older images with an unknown contract or revision refuse startup. Do not roll back to
images predating this startup guard. Bump `DATA_CONTRACT` when stored payload meaning or
financial interpretation changes, even without a SQL migration.

Never delete the financial volume, use a volume-deleting Compose option, or prune financial
volumes. Backups/export/restore remain outside scope; disk loss can destroy financial history.

## Operations

Run as the same deployment user used by GitHub:

```sh
/home/deploy/bin/deploy-app personal-finance-assistant status
/home/deploy/bin/deploy-app personal-finance-assistant logs
```

For a direct health check, select the same rootless endpoint first:

```sh
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"
docker exec finance-assistant python -m app.runtime_health
```

Stop any local poller using the same bot token before deploying. Application logs exclude
secrets and complete conversations; restrict access to both logs and `.env`.

If natural-language requests fail, Telegram displays a safe HTTP status for provider
errors. For HTTP 401/403, check the API key/account access; for HTTP 429, check quota or
retry later. Logs retain the provider exception class/status without its body, API key
or financial message. Timeouts/protocol failures retain the generic fallback. Model-output
grounding failures get one tools-disabled formatting repair within the existing deadline;
invalid repaired financial answers are still rejected.

## Manually reset dummy data through GitHub Actions

This permanently clears **all application data**, including confirmed transactions,
balances, pending confirmations, stored conversation history, scheduled-job receipts,
processed-update receipts and settings. It is a complete fresh start, not a monthly
closing. There is no backup or undo. Messages already visible in Telegram remain there.

1. Commit and push the reset workflow and its scripts to **main**, then wait for the
   normal deployment to finish successfully.
2. Open this repository on GitHub, select **Actions**, then **Reset finance database**.
3. Select **Run workflow**, choose **main**, and enter **RESET DATABASE** exactly in
   the confirmation field. Run it once and wait for a successful result.
4. Send `/balance` to the bot. Available and savings should both be zero. Tracking
   begins again on the reset day in the configured application timezone.

The workflow reuses the existing **production** environment's VPS SSH secrets and the
same deployment account/rootless Docker endpoint as Wardrobe. You do not need an
interactive VPS login or new secrets. It uses the currently deployed local image and
existing `.env`; no image build, image pull or runtime-secret upload is required.

The reset shares GitHub deployment concurrency and the server's `.deploy.lock`. It
checks the expected volume/image, stops the bot through the existing `deploy-app down`
helper, refuses if another container still uses the volume, and acquires the database's
exclusive runtime lock. A single SQLite transaction drops only known application tables
and Alembic's version table. A reset transaction failure rolls back the table changes.
The bot then restarts with its existing image, recreates the empty schema through Alembic,
and must pass its runtime health check. Restart failure still fails the workflow; it
does not imply the data reset was rolled back after a successful reset commit.

The **finance-assistant-data** volume, SQLite file, `.env`, API keys, Compose configuration,
deployment records and other applications are preserved. Maintenance code is uploaded
into a private run-specific directory and removed after the remote attempt; SSH key files
are removed from the runner on exit. Unknown schema, missing storage/image, mismatched
running image/storage or an active database lock prevents the reset. No volume deletion,
automatic restore, image rollback or ordinary-deployment reset is introduced.

This workflow runs only when manually dispatched on main with the explicit confirmation;
pushes, deployments, container startup and `/start` never invoke it. Local verification
uses synthetic SQLite databases and mocked infrastructure; the VPS reset must be launched
by the operator using the steps above.

## Verification

Automated tests execute the deployment/upload scripts with mocked Docker/helper/SSH/rsync,
assert the rootless socket and unchanged Docker configuration, exercise health/helper/pull
failures, and verify immutable image settings, secret cleanup and volume-preserving failure
handling. Real SQLite tests cover fresh migrations, legacy migration preservation,
repeated starts, exclusive runtime locking, migration failure and incompatible rollback.

The optional `bash scripts/container-smoke.sh IMAGE` command remains available for local
synthetic migration/persistence/health/shutdown verification on a Docker-capable machine.
It does not run in GitHub Actions. Deployment still verifies the running application's
health and preserves the financial volume; build/deploy success requires a hosted run.
