#!/usr/bin/env bash
# CI only: entirely synthetic storage and mocked external APIs, never production data.
set -Eeuo pipefail
image=${1:?local image required}
name="finance-ci-${GITHUB_RUN_ID:-local}-$$"
volume="$name-data"
docker volume create "$volume" >/dev/null
cleanup() {
    docker rm -f "$name" >/dev/null 2>&1 || true
    docker volume rm "$volume" >/dev/null
}
trap cleanup EXIT
runtime=(--network none --read-only --tmpfs '/tmp:size=16m,mode=1777'
    --mount "type=volume,source=$volume,target=/data"
    --mount "type=bind,source=$PWD/tests,target=/app/tests,readonly"
    --env DATABASE_URL=sqlite+aiosqlite:////data/smoke.db)
docker run --rm "${runtime[@]}" "$image" python -m tests.container.runtime seed
docker run -d --name "$name" --init "${runtime[@]}" "$image" python -m tests.container.runtime run >/dev/null
healthy=0
for ((attempt=0; attempt<45; attempt++)); do
    if docker exec "$name" python -m app.runtime_health; then healthy=1; break; fi
    sleep 2
done
[[ "$healthy" == 1 ]]
docker stop --time 30 "$name" >/dev/null
[[ $(docker inspect --format '{{.State.ExitCode}}' "$name") == 0 ]]
docker rm "$name" >/dev/null
# New container, same volume: financial records, pending operations and history survive.
docker run --rm "${runtime[@]}" "$image" python -m tests.container.runtime verify
