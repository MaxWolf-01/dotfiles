#!/usr/bin/env bash
# Read back a subset of a restic repository's data and verify it, on a host
# other than the one that backs up into it.
#
# Usage: restic_check.sh <config_file>
#
# Reads the repository at repo_path_local where the config sets one, else at
# repo_path, reading back the subset of its data read_back_data names, such as
# "1%". Each run appends its outcome to the run log (bin/run-log) as the unit
# <config name>-check, working-pc-check for backup/restic/working/pc.conf. A
# damaged repository is mailed (bin/alert-send). A check that could not happen
# is a skip: the age key still encrypted, the ssh agent empty, the target
# unreachable or dropped mid-read, or the repository locked by another run.

set -uo pipefail
case ${1:-} in -h|--help) awk 'NR>1 && !/^#/{exit} NR>1{sub(/^# ?/,""); print}' "$0"; exit 0 ;; esac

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

skip_out() {  # $1 one-line reason
    echo "Skipping $unit: $1"
    log_run skip --reason "$1" ${stats:+--stats "$stats"}
    exit 0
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

repo="${repo_path_local:-${repo_path:-}}"
[ -n "$repo" ] || fail_out "missing config variable repo_path" "$config_file sets neither repo_path_local nor repo_path, so nothing was checked."
for var in password_command read_back_data; do
    [ -n "${!var:-}" ] || fail_out "missing config variable $var" "$config_file sets no $var, so nothing was checked."
done

if [ -z "${SOPS_AGE_KEY_FILE:-}" ]; then
    fail_out "SOPS_AGE_KEY_FILE is not set" \
        "$unit: SOPS_AGE_KEY_FILE is not set, so sops finds no age key. This host's Home Manager config (nix/home/hosts/) sets it; check: systemctl --user show-environment"
fi
[ -f "$SOPS_AGE_KEY_FILE" ] || skip_out "age key not decrypted at $SOPS_AGE_KEY_FILE"

# The agent is empty from every boot until the passphrase is typed, and
# restic would report that as a rejected key. The same gate as
# restic_backup.sh's, for the reasons it gives there: wait a few seconds for
# the socket, skip on an empty agent, fail on none.
if [[ "$repo" == sftp:* ]]; then
    agent_deadline=$(( $(date +%s) + 5 ))
    while :; do
        agent_state=0
        ssh-add -l >/dev/null 2>&1 || agent_state=$?
        [ "$agent_state" -eq 2 ] || break
        [ "$(date +%s)" -lt "$agent_deadline" ] || break
        sleep 0.5
    done
    [ "$agent_state" -ne 1 ] || skip_out "ssh agent holds no key"
    [ "$agent_state" -ne 2 ] || fail_out "no ssh agent at ${SSH_AUTH_SOCK:-<unset>}" \
        "No ssh agent answered, so $repo cannot be reached.

SSH_AUTH_SOCK: ${SSH_AUTH_SOCK:-<unset>}

ssh-agent.service should be running and its socket should be the path above.
Check: systemctl --user status ssh-agent.service"
fi

scope="$read_back_data of data"
log_dir="$HOME/logs/backup"
mkdir -p "$log_dir"
check_output=$(mktemp)
trap 'rm -f "$check_output"' EXIT

echo "Checking $repo ($scope)..."
start=$(date +%s)
# The cache stays off tmpfs, for the reason restic_backup.sh gives at its check.
restic check --repo "$repo" --password-command "$password_command" \
    --cache-dir "$HOME/.cache/restic-check" --read-data-subset="$read_back_data" 2>&1 | tee "$check_output"
rc=${PIPESTATUS[0]}
stats=$(jq -n --arg check_scope "$scope" --argjson duration_s "$(( $(date +%s) - start ))" '$ARGS.named')

[ "$rc" -ne 0 ] || { log_run ok --stats "$(jq '. + {check: "passed"}' <<<"$stats")"; exit 0; }

# restic 0.19.1's exit codes for a check that never reached the data: 10 no
# repository, 11 locked (a backup into it started meanwhile, and the next backup
# starts this check again), 12 a wrong password.
[ "$rc" -ne 11 ] || skip_out "repository locked by another run"
[ "$rc" -ne 10 ] || fail_out "no repository at $repo" "$unit: restic found no repository at $repo, so nothing was checked.

$(tail -n 20 "$check_output")"
[ "$rc" -ne 12 ] || fail_out "wrong password for $repo" "$unit: the password from '$password_command' does not open $repo, so nothing was checked.

$(tail -n 20 "$check_output")"
if reason=$("$bin_dir/restic-unreachable-reason" --repo "$repo" "$check_output"); then
    skip_out "target unreachable: $reason"
fi
# The dropped link restic_backup.sh records as an interrupted check.
if grep -q 'ssh command exited' "$check_output"; then
    skip_out "interrupted: $(grep -m1 'ssh command exited' "$check_output")"
fi

check_log="$log_dir/restic_check_${unit}_$(date +%Y%m%d_%H%M%S).log"
cp "$check_output" "$check_log"
echo "Check log saved to: $check_log"
message="❌ Repository integrity check failed!

📦 $repo

⚠️ The $scope integrity check failed (restic exited $rc). Last lines:
$(tail -n 40 "$check_log")

Full output attached; local copy: $check_log"
alert=$(deliver_alert "⚠️ $unit - Integrity Check Failed" --attach "$check_log" <<<"$message")
log_run fail --reason "$scope integrity check failed" \
    --stats "$(jq --arg check_log "$check_log" --arg alert "$alert" '. + {check: "failed"} + $ARGS.named' <<<"$stats")"
exit 1
