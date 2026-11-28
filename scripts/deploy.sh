#!/usr/bin/env bash
# Invoked inside a protected, versioned bundle. Registry password arrives on stdin.
set -Eeuo pipefail
umask 077

image=${1:?immutable image required}
root=${2:?deployment directory required}
actor=${3:?registry username required}
[[ "$image" =~ ^ghcr\.io/[a-z0-9._-]+/personal-finance-assistant:[a-f0-9]{40}@sha256:[a-f0-9]{64}$ ]] || exit 2
[[ "$root" =~ ^/[a-zA-Z0-9/_.-]+$ && "$root" != / ]] || exit 2
root=$(cd -- "$root" && pwd -P)
[[ "$root" != / ]] || exit 2
[[ "$actor" =~ ^[a-zA-Z0-9_-]+$ ]] || exit 2
bundle=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ "$bundle" == "$root"/releases/* ]] || exit 2
release=${bundle##*/}
[[ "$release" =~ ^[a-f0-9]{40}-[0-9]+-[0-9]+$ ]] || exit 2
[[ "$bundle" == "$root/releases/$release" ]] || exit 2
[[ -f "$bundle/.env" && -f "$bundle/docker-compose.yml" ]] || exit 2
chmod 700 "$root" "$root/releases" "$bundle"
chmod 600 "$bundle/.env"

# The lock covers login, pull, migration, replacement, health and rollback.
exec 9>"$root/.deploy.lock"
flock -w 300 9
previous=
if [[ -f "$root/current.release" ]]; then
    IFS= read -r previous < "$root/current.release"
    [[ "$previous" =~ ^[a-f0-9]{40}-[0-9]+-[0-9]+$ && "$previous" != "$release" ]] || exit 2
    [[ -f "$root/releases/$previous/release.env" && -f "$root/releases/$previous/.env" ]] || exit 2
fi
auth=$(mktemp -d "$root/.registry.XXXXXX")
export DOCKER_CONFIG=$auth
stopped=0
contract=

compose_at() {
    local directory=$1
    shift
    docker compose --project-name finance-assistant --project-directory "$directory" \
        --env-file "$directory/release.env" -f "$directory/docker-compose.yml" "$@"
}

wait_healthy() {
    local directory=$1 id state
    local deadline=$((SECONDS + 120))
    while (( SECONDS < deadline )); do
        id=$(compose_at "$directory" ps -q finance-assistant) || return 1
        if [[ -n "$id" ]]; then
            state=$(docker inspect --format \
                '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}missing{{end}}' \
                "$id") || return 1
            case "$state" in
                'running healthy') return 0 ;;
                'exited '*|'dead '*|'restarting '*|*' unhealthy'|*' missing') return 1 ;;
            esac
        fi
        sleep 2
    done
    return 1
}

finish() {
    local status=$?
    local migration_state
    trap - EXIT
    set +e
    if (( status != 0 && stopped == 1 )); then
        printf '%s\n' 'Deployment failed; stopping the replacement before considering rollback.' >&2
        if compose_at "$bundle" stop --timeout 30 finance-assistant; then
            migration_state=$(docker ps --all --filter 'name=^/finance-assistant-migration$' \
                --format '{{.State}}') || migration_state=unknown
            if [[ -n "$migration_state" && "$migration_state" != exited && "$migration_state" != dead ]]; then
                printf '%s\n' 'Migration completion is unverified; automatic rollback refused.' >&2
            elif [[ -n "$previous" && -n "$contract" ]] && \
                compose_at "$root/releases/$previous" run --rm --no-deps --entrypoint python \
                    finance-assistant -m app.deployment compatible "$contract"; then
                if compose_at "$root/releases/$previous" up -d --no-deps --force-recreate finance-assistant && \
                    wait_healthy "$root/releases/$previous"; then
                    printf '%s\n' 'Previous compatible release restarted; this deployment still failed.' >&2
                else
                    compose_at "$root/releases/$previous" stop --timeout 30 finance-assistant
                    printf '%s\n' 'Rollback health failed; the bot remains stopped.' >&2
                fi
            else
                printf '%s\n' 'No verified compatible rollback; the bot remains stopped. Do not downgrade the database.' >&2
            fi
        else
            printf '%s\n' 'Could not verify replacement stop; automatic rollback refused.' >&2
        fi
    fi
    docker logout ghcr.io >/dev/null 2>&1
    rm -f -- "$auth/config.json"
    rmdir -- "$auth"
    exit "$status"
}
trap finish EXIT
trap 'exit 143' TERM HUP
trap 'exit 130' INT
docker login ghcr.io --username "$actor" --password-stdin >/dev/null
printf 'APP_IMAGE=%s\n' "$image" > "$bundle/release.env"
docker pull "$image"
compose_at "$bundle" config --quiet
compose_at "$bundle" run --rm --no-deps --entrypoint python finance-assistant -m app.deployment validate
contract=$(compose_at "$bundle" run --rm --no-deps --entrypoint python finance-assistant -m app.deployment contract)
[[ "$contract" =~ ^finance-v[0-9]+$ ]]
if docker container inspect finance-assistant-migration >/dev/null 2>&1; then
    printf '%s\n' 'An earlier migration container still exists; deployment refused.' >&2
    exit 1
fi
if [[ -n "$previous" ]]; then
    compose_at "$root/releases/$previous" stop --timeout 30 finance-assistant
else
    # Refuse to take over a poller not managed by this deployment directory.
    if docker container inspect finance-assistant >/dev/null 2>&1; then
        printf '%s\n' 'An unmanaged finance-assistant container exists; deployment refused.' >&2
        exit 1
    fi
fi
stopped=1
compose_at "$bundle" run --rm --no-deps --name finance-assistant-migration \
    finance-assistant alembic upgrade head
compose_at "$bundle" up -d --no-deps --force-recreate finance-assistant
wait_healthy "$bundle"
printf '%s\n' "$release" > "$root/current.release.next"
mv -f -- "$root/current.release.next" "$root/current.release"
stopped=0
printf '%s\n' 'Deployment healthy; immutable release recorded.'
