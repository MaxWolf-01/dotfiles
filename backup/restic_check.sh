#!/usr/bin/env bash
# Read a restic repository's data back on the host whose disk holds it, so no
# other host has to download it to verify it.
#
# Usage: restic_check.sh <config_file>
#
# Reads the repository at repo_path_local in the config, reading back the
# subset of its data local_check_data names, such as "1%".
# Each run appends its outcome to the run log (bin/run-log) as the unit
# <config name>-check, working-pc-check for backup/restic/working/pc.conf. A
# damaged repository is mailed (bin/alert-send); an age key still encrypted,
# or a lock another run held for the whole wait, is a skip.
#
# Environment:
#   RESTIC_CHECK_LOCK_WAIT  how long to wait for a lock another run holds
#                           (default 1h)

set -uo pipefail
case ${1:-} in -h|--help) awk 'NR>1 && !/^#/{exit} NR>1{sub(/^# ?/,""); print}' "$0"; exit 0 ;; esac

# Long enough for the backup that writes the repository to finish, prune and
# check included: restic check locks the repository exclusively.
lock_wait="${RESTIC_CHECK_LOCK_WAIT:-1h}"

bin_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../bin" && pwd)"

config_file="${1:-}"
if [ -z "$config_file" ] || [ ! -f "$config_file" ]; then
    echo "Usage: $(basename "$0") <config_file>" >&2
    exit 2
fi
source "$config_file"
unit="$("$bin_dir/restic-config-name" "$config_file")-check" || exit 2

log_run() {
    "$bin_dir/run-log" "$unit" "$@" || true
}

# Deliver one alert and print what happened to it, for the run log's stats.
deliver_alert() {
    if "$bin_dir/alert-send" "$@"; then
        echo delivered
    else
        echo "delivery failed (alert-send exited $?)"
    fi
}

fail_out() {  # $1 one-line reason, $2 the alert's text
    local alert
    alert=$(deliver_alert "❌ $unit - Check Failed" <<<"$2")
    log_run fail --reason "$1" --stats "$(jq -n --arg alert "$alert" '$ARGS.named')"
    echo "$2" >&2
    exit 1
}

for var in repo_path_local password_command local_check_data; do
    [ -n "${!var:-}" ] || fail_out "missing config variable $var" "$config_file sets no $var, so nothing was checked."
done

if [ -z "${SOPS_AGE_KEY_FILE:-}" ]; then
    fail_out "SOPS_AGE_KEY_FILE is not set" \
        "$unit: SOPS_AGE_KEY_FILE is not set, so sops finds no age key. This host's Home Manager config (nix/home/hosts/) sets it; check: systemctl --user show-environment"
fi
if [ ! -f "$SOPS_AGE_KEY_FILE" ]; then
    echo "Skipping $unit: age key not available at $SOPS_AGE_KEY_FILE (decrypt it first)"
    log_run skip --reason "age key not decrypted at $SOPS_AGE_KEY_FILE"
    exit 0
fi

scope="$local_check_data of data"

log_dir="$HOME/logs/backup"
mkdir -p "$log_dir"
check_output=$(mktemp)
trap 'rm -f "$check_output"' EXIT

echo "Checking $repo_path_local ($scope)..."
start=$(date +%s)
# The cache stays off tmpfs, for the reason restic_backup.sh gives at its check.
restic check --repo "$repo_path_local" --password-command "$password_command" \
    --retry-lock "$lock_wait" --cache-dir "$HOME/.cache/restic-check" --read-data-subset="$local_check_data" 2>&1 | tee "$check_output"
rc=${PIPESTATUS[0]}
stats=$(jq -n --arg check_scope "$scope" --argjson duration_s "$(( $(date +%s) - start ))" '$ARGS.named')

# restic 0.19.1 exits 11 when it could not lock the repository.
if [ "$rc" -eq 11 ]; then
    echo "Skipping $unit: the repository stayed locked for $lock_wait"
    log_run skip --reason "repository stayed locked for $lock_wait" --stats "$stats"
    exit 0
fi
if [ "$rc" -eq 0 ]; then
    log_run ok --stats "$(jq '. + {check: "passed"}' <<<"$stats")"
    exit 0
fi

check_log="$log_dir/restic_check_${unit}_$(date +%Y%m%d_%H%M%S).log"
cp "$check_output" "$check_log"
echo "Check log saved to: $check_log"
message="❌ Repository integrity check failed!

📦 $repo_path_local

⚠️ The $scope integrity check failed (restic exited $rc). Last lines:
$(tail -n 40 "$check_log")

Full output attached; local copy: $check_log"
alert=$(deliver_alert "⚠️ $unit - Integrity Check Failed" --attach "$check_log" <<<"$message")
log_run fail --reason "$scope integrity check failed" \
    --stats "$(jq --arg check_log "$check_log" --arg alert "$alert" '. + {check: "failed"} + $ARGS.named' <<<"$stats")"
exit 1
