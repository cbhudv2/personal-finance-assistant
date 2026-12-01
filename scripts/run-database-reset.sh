#!/usr/bin/env bash
# Manual GitHub runner entry point; never invoked by normal build/deploy workflows.
set -Eeuo pipefail
umask 077
[[ "${CONFIRMATION:-}" == 'RESET DATABASE' ]] || exit 2
: "${VPS_HOST:?}" "${VPS_USER:?}" "${VPS_PORT:?}" "${VPS_SSH_PRIVATE_KEY:?}" "${VPS_KNOWN_HOSTS:?}"
[[ "$VPS_HOST" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || exit 2
[[ "$VPS_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || exit 2
[[ "$VPS_PORT" =~ ^[0-9]{1,5}$ && "$VPS_PORT" -gt 0 && "$VPS_PORT" -le 65535 ]] || exit 2
[[ "$GITHUB_RUN_ID" =~ ^[0-9]+$ && "$GITHUB_RUN_ATTEMPT" =~ ^[0-9]+$ ]] || exit 2
root=/srv/apps/personal-finance-assistant
remote="$root/.reset-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
temporary=$(mktemp -d "${RUNNER_TEMP:-/tmp}/finance-reset.XXXXXX")
cleanup() {
    rm -f -- "$temporary/id" "$temporary/known_hosts"
    rmdir -- "$temporary"
}
trap cleanup EXIT
printf '%s\n' "$VPS_SSH_PRIVATE_KEY" > "$temporary/id"
printf '%s\n' "$VPS_KNOWN_HOSTS" > "$temporary/known_hosts"
chmod 600 "$temporary/id" "$temporary/known_hosts"
ssh_options=(-i "$temporary/id" -p "$VPS_PORT" -o StrictHostKeyChecking=yes
    -o "UserKnownHostsFile=$temporary/known_hosts" -o IdentitiesOnly=yes -o BatchMode=yes
    -o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=3)
# Both paths contain only fixed strings and validated numeric run identifiers.
# shellcheck disable=SC2029
ssh "${ssh_options[@]}" "$VPS_USER@$VPS_HOST" \
    "umask 077; mkdir -p '$remote'; chmod 700 '$remote'"
printf -v transport '%q ' ssh "${ssh_options[@]}"
rsync -az -e "$transport" scripts/reset-database.sh scripts/reset_database.py \
    "$VPS_USER@$VPS_HOST:$remote/"
# No user-controlled text or secrets are interpolated into the remote command.
# shellcheck disable=SC2029
ssh "${ssh_options[@]}" "$VPS_USER@$VPS_HOST" \
    "bash '$remote/reset-database.sh' 'RESET DATABASE'"
