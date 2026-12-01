#!/usr/bin/env bash
# Remote maintenance: preserve the volume, credentials, images and all other apps.
set -Eeuo pipefail
umask 077
[[ "${1:-}" == 'RESET DATABASE' ]] || exit 2
root=${2:-/srv/apps/personal-finance-assistant}
helper=${DEPLOY_HELPER:-/home/deploy/bin/deploy-app}
[[ "$root" =~ ^/[a-zA-Z0-9/_.-]+$ && "$root" != / ]] || exit 2
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ -f "$source_dir/reset_database.py" && -x "$helper" ]] || exit 2
cd -- "$root"
root=$(pwd -P)
[[ "${source_dir%/*}" == "$root" && "${source_dir##*/}" =~ ^\.reset-[0-9]+-[0-9]+$ ]] || exit 2
[[ -f .env && -f compose.yaml ]] || exit 2
exec 9>.deploy.lock
flock -w 300 9
XDG_RUNTIME_DIR="/run/user/$(id -u)"
export XDG_RUNTIME_DIR
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR}/docker.sock"
unset DOCKER_CONTEXT
needs_restart=0
# Cleanup is called by the EXIT trap, including explicit failure exits.
# shellcheck disable=SC2317,SC2329
finish() {
    local status=$?
    trap - EXIT
    set +e
    if (( status != 0 && needs_restart == 1 )); then
        printf '%s\n' 'Reset failed; attempting to restart without changing the database further.' >&2
        docker compose up -d --pull never --wait --wait-timeout 120
    fi
    # Delete only the uploaded maintenance code, never app configuration/storage.
    rm -f -- "$source_dir/reset_database.py" "$source_dir/reset-database.sh"
    rmdir -- "$source_dir" 2>/dev/null || true
    exit "$status"
}
trap finish EXIT
trap 'exit 143' TERM HUP
trap 'exit 130' INT
docker info >/dev/null
docker volume inspect finance-assistant-data >/dev/null
image=$(docker compose config --images)
[[ "$image" =~ ^ghcr\.io/[a-z0-9._-]+/personal-finance-assistant:[a-f0-9]{40}@sha256:[a-f0-9]{64}$ ]] || exit 2
docker image inspect "$image" >/dev/null
if mounted=$(docker inspect --format \
    '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' \
    finance-assistant 2>/dev/null); then
    if [[ "$mounted" != finance-assistant-data ]]; then
        printf '%s\n' 'Reset refused: the running bot uses unexpected storage.' >&2
        exit 1
    fi
    current_image=$(docker inspect --format '{{.Config.Image}}' finance-assistant)
    if [[ "$current_image" != "$image" ]]; then
        printf '%s\n' 'Reset refused: deployed and configured images differ; deploy first.' >&2
        exit 1
    fi
fi
needs_restart=1
"$helper" personal-finance-assistant down
active=$(docker ps -q --filter volume=finance-assistant-data)
if [[ -n "$active" ]]; then
    needs_restart=0
    printf '%s\n' 'Reset refused: another container still uses the financial volume.' >&2
    exit 1
fi
docker run --rm -i --pull never --network none --read-only \
    --tmpfs /tmp:size=16m,mode=1777 \
    --mount type=volume,source=finance-assistant-data,target=/data \
    --entrypoint python "$image" - < "$source_dir/reset_database.py"
docker compose up -d --pull never --wait --wait-timeout 120
needs_restart=0
printf '%s\n' 'Database reset completed; bot restarted. Check /balance in Telegram.'
