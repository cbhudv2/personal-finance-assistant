# Deployment

The pipeline follows the supplied [VPS workflow example](examples/ci-example.yml): GHCR,
strict SSH, a protected runtime environment, rsync and an SSH deployment session. This
application carries its own deployment script; it does not depend on the other app's
`/home/deploy/bin/deploy-app` helper. Nothing is deployed until these files are committed
and pushed and the required GitHub settings are present.

## GitHub setup

Create the **production** environment in repository Settings → Environments. Add:

| Environment secret | Value |
|---|---|
| `VPS_HOST` | VPS hostname or IPv4 address |
| `VPS_USERNAME` | Deployment user; `VPS_USER` is also accepted |
| `VPS_SSH_PRIVATE_KEY` | Private deployment key, including its header/footer |
| `VPS_KNOWN_HOSTS` | Trusted SSH host-key line, verified independently |
| `TELEGRAM_BOT_TOKEN` | Finance assistant's bot token |
| `TELEGRAM_CHAT_ID` | Authorized user's positive private chat ID |
| `MISTRAL_API_KEY` | Mistral API key |

Optional: `VPS_PORT` (defaults to 22), `MISTRAL_MODEL` (defaults to
`zai-glm-5-3-flash`). The example's environment variables `VPS_HOST` and `VPS_USER`
also work as fallbacks; secrets take precedence. `VPS_PORT`/`MISTRAL_MODEL` can also be
environment variables. `GITHUB_TOKEN` is supplied automatically; no registry PAT is needed
for this workflow's private image pull. Grant the repository access to its GHCR package
if the package was previously created outside this repository.

As requested, application secrets are supplied through GitHub's production environment.
Only the deployment job receives them. They are written to a mode-0600 temporary `.env`,
transferred over SSH to a protected release directory, and removed from the runner at
exit. They are absent from the build context, image, test job and published artifacts.
The VPS keeps each release's protected `.env` so a compatible rollback uses its matching
configuration. Do not publish release directories or upload them as artifacts.

For port 22, `VPS_KNOWN_HOSTS` normally starts with the hostname/IP; nonstandard ports use
`[hostname]:port`. Obtain the host key through your trusted VPS management channel.
The workflow never accepts a new/unverified key automatically.

Protect `main` and restrict production-environment deployment branches to `main`.
Pushes to `main` run quality checks, build and smoke-test an image, publish it, then deploy.
Pull requests run quality checks without production secrets or deployment. Re-run the CI
workflow on a failed main commit to retry deployment; each attempt gets a separate bundle.
`deploy.yml` is reusable and is invoked only after the same run's quality job passes.

## VPS prerequisites

Use Linux **amd64**, matching the supplied workflow's build architecture. Install Docker
Engine, **Docker Compose 2.30+**, Bash, rsync, SSH and `flock` (util-linux). Compose 2.30+
is needed for [raw environment files](https://docs.docker.com/reference/compose-file/services/),
which preserve literal `$`, quotes and `#` characters in secrets. There are no application
ports to expose; the bot makes outbound HTTPS connections to Telegram/Mistral.

The deployment user must be allowed to use Docker and write the app directory. If the
existing VPS setup already provides this, only GitHub settings are needed. Otherwise,
run once as a VPS administrator, replacing `deploy` with that user's name/group:

```sh
sudo install -d -m 700 -o deploy -g deploy /srv/apps/personal-finance-assistant
```

Allow that user's deployment public key in its `authorized_keys`. Docker access grants
privileged host access; use a dedicated deployment account/key. The workflow does not
install Docker, alter your SSH configuration, or modify the other app's deployment helper.

The runtime runs as UID/GID **10001**, with a read-only root filesystem, a temporary
`/tmp`, dropped Linux capabilities and no published ports. A fresh Docker volume inherits
the image's writable `/data` ownership. An existing financial volume must already be
writable by UID/GID 10001; the deploy script never recursively changes financial storage.

## Files and persistent storage

```text
/srv/apps/personal-finance-assistant/
├── .deploy.lock
├── current.release                    # atomically recorded healthy release ID
└── releases/
    └── COMMIT_SHA-RUN_ID-ATTEMPT/
        ├── .env                       # 0600, runtime secrets
        ├── release.env                # exact image tag AND digest
        ├── docker-compose.yml
        └── deploy.sh
```

All releases use the same Compose project, service/container name `finance-assistant`,
and explicitly named volume **finance-assistant-data** mounted at `/data`. The database
URL is fixed to `sqlite+aiosqlite:////data/finance.db` in Compose. SQLite, WAL/SHM files,
confirmed records, pending operations, chat history and job receipts survive replacements
and reboots. No synchronization runs against Docker's data directory. Old release
configuration stays available; this is not a backup or copy of financial data.

Never remove `finance-assistant-data`, prune used/financial volumes, or use Compose's
volume-deletion option. Backups/restore/export are outside scope: disk loss or a destructive
migration can permanently destroy history.

## Deployment and failure behavior

The deploy job checks out the tested SHA and uploads only a uniquely named protected
bundle. No files are synchronized with deletion enabled. Under a server-side `flock`,
the script logs into GHCR with a temporary Docker configuration, validates the immutable
SHA/digest reference, pulls it, and validates Compose/application settings before stopping
the existing bot. The registry credential/configuration is removed when the script exits.

The previous poller is stopped gracefully before Alembic runs against the persistent
volume. The replacement then starts; health verification waits up to 120 seconds under
normal Docker response times. A local readiness marker is set after startup recovery,
scheduler setup and command registration, when polling starts. An event-loop heartbeat
updates every 10 seconds and expires after 45 seconds. The probe neither calls Mistral
nor requires Mistral availability. The marker is removed on shutdown; SIGTERM is handled
by aiogram and clients/tasks close within the 30-second container grace period.

Only a healthy release becomes `current.release`. A failure is reported to GitHub even
if rollback succeeds. Before rollback, the replacement must stop successfully and the
named migration container must be absent or verifiably stopped; an unknown status refuses
rollback. An earlier migration container
also blocks a new deployment before the poller is stopped. The old
image must recognize the new release's data-contract version, exactly match the actual
Alembic revision, and parse persisted operation/job payloads in a read-only check. Its
own Compose file and runtime environment are used. If compatibility or rollback health
fails, the bot remains stopped and the workflow fails. There is no automatic database
downgrade or restore. Increase `DATA_CONTRACT` in `app/deployment.py` whenever persisted
payload meaning or financial interpretation changes, even without a schema migration.

Deployments are serialized in GitHub and on the VPS. SIGTERM/SIGHUP trigger failure
cleanup where the process can still run. A forced kill, daemon/host crash or network
failure can interrupt cleanup; inspect the VPS state before retrying. A container without
a recorded managed release is refused rather than taken over automatically.

## Operations

Read the current release ID from `current.release`, then use its directory explicitly:

```sh
cd /srv/apps/personal-finance-assistant
release=$(cat current.release)
cd "releases/$release"
docker compose --project-name finance-assistant --env-file release.env ps
docker compose --project-name finance-assistant --env-file release.env logs --tail 100
docker exec finance-assistant python -m app.runtime_health
```

Logs exclude secrets/conversations by application design, but keep access restricted.
Docker rotates logs at 10 MB × 3. Stop a locally running bot using this token before the
first VPS start; one poller/scheduler is supported.

If deployment fails, GitHub's job output distinguishes preflight, replacement health,
compatibility refusal and rollback health. Do not force an older image against a newer
schema. Fix the error and push/re-run a tested main commit. For an interrupted first
deployment, inspect the container and uploaded bundle on the VPS; stop that container
before retrying if no `current.release` was recorded.

## Verification status

Local checks exercise real SQLite migration preservation, read-only compatibility,
readiness/heartbeat lifecycle and the actual Bash deploy script with mocked Docker.
The script tests cover pull/config/lock/migration/start/health failures, compatible rollback,
refused rollback, rollback-health failure and first-deployment takeover protection.
Compose 2.30.3 configuration, ShellCheck and Actionlint are validated locally.

CI additionally builds the real image and runs `scripts/container-smoke.sh` with networking
disabled and synthetic storage. It checks non-root execution, migrations, financial/pending
and chat persistence across container replacement, readiness and graceful SIGTERM exit.
Only after that passes is the same image pushed to GHCR.

Docker Engine is unavailable in the implementation workspace, so the image smoke test
has not yet run locally. No GitHub CI run or VPS deployment has been performed here.
Phase 6 production acceptance (AT-23/AT-37 on the real container/VPS) remains pending the
first successful CI/image smoke test and healthy deployment with your environment secrets.
