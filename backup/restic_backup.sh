#!/usr/bin/env bash
# Restic backup wrapper. Every run appends its outcome and stats to the run log
# (bin/run-log); an alert email (bin/alert-send) is reserved for the failures a
# person has to act on, which is every failure this script can name. A green run
# and a deliberate skip — dataset unmounted, age key still encrypted — are silent.

set -uo pipefail

# Usage: restic_backup.sh <config_file>
#
# Expected config variables:
# repo_path - Path to restic repository
# password_command - Command to output password (e.g., "sops -d /path/to/password")
# backup_dirs_file - File containing directories to backup (relative paths)
# base_path - Base path to prepend to directories (e.g., $HOME or $HOME/data-mirror/laptop)
# exclude_file - (optional) File containing exclude patterns
# compression - Compression level (max, auto, off)
# keep_last - Number of latest snapshots to keep
# keep_daily - Number of daily snapshots to keep
# keep_weekly - Number of weekly snapshots to keep
# keep_monthly - Number of monthly snapshots to keep
# check_data - (optional) "true", "false", or percentage like "5%" (default: false)
# show_progress - (optional) "true" or "false" to show backup progress (default: false)
# require_mount - (optional) Path that must be a mountpoint: missing before the run is a skip,
#                 gone after it is a failure. Read from the environment as well as the config,
#                 so a caller that owns the mount can pass it (backup/sshfs_backup.sh)
# backup_opts - (optional) Extra flags for `restic backup`, word-split (e.g. "--ignore-inode")
# unused - (optional) Why the set has nothing to back up now: the run is a skip that gives it
# read_back_host - (optional) ssh host whose <unit>-check this run starts once it is done

# Reached relative to this script, not through PATH: the systemd units pin
# their own PATH and none of them carries ~/bin.
bin_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../bin" && pwd)"
run_log_bin="$bin_dir/run-log"
unreachable_reason="$bin_dir/restic-unreachable-reason"
alert_send_bin="$bin_dir/alert-send"

# Recording the run must never decide whether the backup succeeded: run-log
# explains itself on stderr and the backup carries on.
log_run() {
    "$run_log_bin" "$config_name" "$@" || true
}

# Deliver one alert and print what happened to it, for the run log's stats:
# delivery failure is recorded there, and never changes the run's own outcome
# (decisions/0002-alerts-by-email.md).
deliver_alert() {
    if "$alert_send_bin" "$@"; then
        echo delivered
    else
        echo "delivery failed (alert-send exited $?)"
    fi
}

# A failure that needs a human: notify, record, stop. $1 is the one-line reason
# for the run log, $2 the full text for the alert.
fail_out() {
    local reason="$1"
    local detail="$2"

    local alert
    alert=$(deliver_alert "❌ $config_name - Backup Failed" <<<"$detail")
    log_run fail --reason "$reason" --stats "$(jq -n --arg alert "$alert" '$ARGS.named')"
    echo "$detail" >&2
    exit 1
}

config_file="${1:-}"
if [ -z "$config_file" ] || [ ! -f "$config_file" ]; then
    echo "Usage: $0 <config_file>"
    exit 1
fi

source "$config_file"

config_name="$("$bin_dir/restic-config-name" "$config_file")" || exit 1

if [ -n "${unused:-}" ]; then
    echo "Skipping $config_name: $unused"
    log_run skip --reason "$unused"
    exit 0
fi

# Validate required variables before using them (set -u would exit silently otherwise)
required_vars="repo_path password_command backup_dirs_file base_path compression keep_last keep_daily keep_weekly keep_monthly"
missing_vars=""
for var in $required_vars; do
    if [ -z "${!var:-}" ]; then
        missing_vars="$missing_vars $var"
    fi
done
if [ -n "$missing_vars" ]; then
    fail_out "missing config variables:$missing_vars" \
        "Missing required config variables:$missing_vars"
fi

# Optional: abort if a required mountpoint isn't mounted (e.g., encrypted ZFS datasets)
# Prevents creating empty snapshots that could push out real data via retention.
if [ -n "${require_mount:-}" ]; then
    if ! mountpoint -q "$require_mount"; then
        echo "Skipping $config_name: $require_mount is not mounted"
        log_run skip --reason "$require_mount is not mounted"
        exit 0
    fi
fi

# Each host's Home Manager config says where its age key is (nix/home/hosts/).
if [ -z "${SOPS_AGE_KEY_FILE:-}" ]; then
    fail_out "SOPS_AGE_KEY_FILE is not set" \
        "$config_name: SOPS_AGE_KEY_FILE is not set, so sops finds no age key. This host's Home Manager config (nix/home/hosts/) sets it; check: systemctl --user show-environment"
fi
# Skip while the key is still encrypted at rest (pc, until the first login)
if [ ! -f "$SOPS_AGE_KEY_FILE" ]; then
    echo "Skipping $config_name: age key not available at $SOPS_AGE_KEY_FILE (decrypt it first)"
    log_run skip --reason "age key not decrypted at $SOPS_AGE_KEY_FILE"
    exit 0
fi

# An sftp repository is reached with the key the ssh agent holds, and the agent
# is empty from every boot until someone types the passphrase. That is expected
# unavailability, like a locked age key: skip, and let backup-catchup.target run
# this again when the key lands. A key the server rejects is a different event
# and stays a failure below. Nothing restic prints tells the two apart — only
# local state does, which is why the question is asked here and not of the error.
if [[ "$repo_path" == sftp:* ]]; then
    # ssh-agent.service is Type=simple, so systemd calls it started the moment it
    # forks — before `ssh-agent -D -a` has bound its socket. A unit ordered after
    # it can arrive in that gap, and finding no agent wakes someone, so let the
    # socket have a few seconds to appear before believing it is not coming.
    agent_deadline=$(( $(date +%s) + 5 ))
    while :; do
        agent_state=0
        ssh-add -l >/dev/null 2>&1 || agent_state=$?
        [ "$agent_state" -eq 2 ] || break
        [ "$(date +%s)" -lt "$agent_deadline" ] || break
        sleep 0.5
    done
    if [ "$agent_state" -eq 1 ]; then
        echo "Skipping $config_name: the ssh agent holds no key"
        log_run skip --reason "ssh agent holds no key"
        exit 0
    fi
    if [ "$agent_state" -eq 2 ]; then
        fail_out "no ssh agent at ${SSH_AUTH_SOCK:-<unset>}" \
            "No ssh agent answered, so $repo_path cannot be reached.

SSH_AUTH_SOCK: ${SSH_AUTH_SOCK:-<unset>}

ssh-agent.service should be running and its socket should be the path above.
Check: systemctl --user status ssh-agent.service"
    fi
fi

format_bytes() {
    local bytes=$1
    if (( bytes < 1024 )); then
        echo "${bytes} B"
    elif (( bytes < 1048576 )); then
        echo "$((bytes / 1024)) KB"
    elif (( bytes < 1073741824 )); then
        echo "$((bytes / 1048576)) MB"
    else
        echo "$((bytes / 1073741824)) GB"
    fi
}

format_duration() {
    local seconds=$1
    local hours=$((seconds / 3600))
    local minutes=$(((seconds % 3600) / 60))
    local secs=$((seconds % 60))

    if (( hours > 0 )); then
        echo "${hours}h ${minutes}m ${secs}s"
    elif (( minutes > 0 )); then
        echo "${minutes}m ${secs}s"
    else
        echo "${secs}s"
    fi
}

log_dir="$HOME/logs/backup"
mkdir -p "$log_dir"

# Does the repository exist? --no-lock, because the probe only reads the config:
# a lock an interrupted run left behind must not read as a missing repository.
timestamp=$(date +%Y%m%d_%H%M%S)
repo_check_log="$log_dir/repo_check_${config_name}_${timestamp}.log"
if ! restic --repo "$repo_path" --password-command "$password_command" --no-lock cat config >"$repo_check_log" 2>&1; then
    # An unreachable target is expected: rsync.net down, pc off, no network.
    # Nobody is woken for it; the skip lands in the run log, which is where a
    # streak of them shows up.
    if reason=$("$unreachable_reason" --repo "$repo_path" "$repo_check_log"); then
        echo "Skipping $config_name: cannot reach $repo_path ($reason)"
        log_run skip --reason "target unreachable: $reason"
        exit 0
    fi

    # Only restic's own words for "there is nothing here" may lead to an init.
    # Every other failure is a repository that may well exist, and initialising
    # over it fails while naming a cause that was never true. restic 0.19.1:
    #   Fatal: repository does not exist: unable to open config file: ...
    if ! grep -q 'repository does not exist' "$repo_check_log"; then
        fail_out "could not open repository at $repo_path" \
            "Could not open the restic repository at $repo_path. restic did not say
the repository was missing, so nothing was initialised.

ERROR OUTPUT:
$(cat "$repo_check_log" 2>/dev/null)

Log: $repo_check_log
Config: $config_file
Repo: $repo_path
Password command: $password_command"
    fi

    echo "Initializing restic repository at $repo_path"
    init_log="$log_dir/repo_init_${config_name}_${timestamp}.log"
    if ! restic init --repo "$repo_path" --password-command "$password_command" >"$init_log" 2>&1; then
        error_details=$(cat "$init_log" "$repo_check_log" 2>/dev/null)
        fail_out "could not initialise repository at $repo_path" \
            "Failed to initialize restic repository at $repo_path

ERROR OUTPUT:
$error_details

Logs: $repo_check_log, $init_log
Config: $config_file
Repo: $repo_path
Password command: $password_command"
    fi
fi

# Remove stale locks (>30min unrefreshed or dead PID on same host)
restic --repo "$repo_path" --password-command "$password_command" unlock 2>/dev/null

backup_output=$(mktemp)
error_log=$(mktemp)
repo_stats_out=$(mktemp)
check_output=$(mktemp)
trap "rm -f $backup_output $error_log $repo_stats_out $check_output" EXIT

echo "Starting backup for $config_name..."
backup_start_time=$(date +%s)

export RESTIC_PROGRESS_FPS=0.05 # every 20s
# Determine if we should calculate progress estimate (default: false for cron jobs)
if [ "${show_progress:-false}" = "true" ]; then
    scan_option=""
else
    scan_option="--no-scan"
fi

# Build exclude options if exclude file(s) are specified
exclude_opts=""
if [ -n "${exclude_file:-}" ]; then
    # Support multiple exclude files separated by colons
    IFS=':' read -ra EXCLUDE_FILES <<< "$exclude_file"
    for ef in "${EXCLUDE_FILES[@]}"; do
        if [ -f "$ef" ]; then
            exclude_opts="$exclude_opts --exclude-file=$ef"
            echo "Using exclude file: $ef"
        fi
    done
fi

sed "s|^|$base_path/|" "$backup_dirs_file" | \
   restic --repo "$repo_path" backup \
    --option compression="$compression" \
    --files-from-verbatim - \
    --password-command "$password_command" \
    $exclude_opts \
    $scan_option \
    ${backup_opts:-} \
    --json 2>"$error_log" | tee "$backup_output"
backup_exit=${PIPESTATUS[1]}

# 0 = clean, 3 = snapshot created but some files unreadable (e.g. race with
# ephemeral files). Real failures are exit 1/2.
if [ "$backup_exit" -eq 0 ] || [ "$backup_exit" -eq 3 ]; then
    had_warnings=$([ "$backup_exit" -eq 3 ] && echo true || echo false)
    backup_success=true
    backup_end_time=$(date +%s)
    backup_duration=$((backup_end_time - backup_start_time))

    snapshot_id=""
    files_new=0
    files_changed=0
    files_unmodified=0
    total_files_processed=0
    data_added=0
    data_added_packed=0
    total_bytes_processed=0

    if [ -s "$backup_output" ]; then
        summary_json=$(grep '"message_type":"summary"' "$backup_output" | tail -1)
        if [ -n "$summary_json" ]; then
            snapshot_id=$(echo "$summary_json" | jq -r '.snapshot_id // empty' | cut -c1-8)
            files_new=$(echo "$summary_json" | jq -r '.files_new // 0')
            files_changed=$(echo "$summary_json" | jq -r '.files_changed // 0')
            files_unmodified=$(echo "$summary_json" | jq -r '.files_unmodified // 0')
            total_files_processed=$(echo "$summary_json" | jq -r '.total_files_processed // 0')
            data_added=$(echo "$summary_json" | jq -r '.data_added // 0')
            data_added_packed=$(echo "$summary_json" | jq -r '.data_added_packed // 0')
            total_bytes_processed=$(echo "$summary_json" | jq -r '.total_bytes_processed // 0')
        fi
    fi

    # The mountpoint is checked again, because a source mount can go away while
    # the run is in flight, and then the snapshot covers a tree that was partly
    # or wholly missing. restic cannot tell that from an ordinary race with
    # ephemeral files, so nothing above this notices. Retention keeps the most
    # recent snapshot of each day, so re-running is what repairs the day; that
    # makes this a failure to report rather than anything to undo here.
    if [ -n "${require_mount:-}" ] && ! mountpoint -q "$require_mount"; then
        fail_out "$require_mount went away mid-run" \
            "$require_mount was mounted when this run started and is gone now, so
snapshot ${snapshot_id:-<none written>} may cover a partial tree.

restic exited $backup_exit and processed $total_files_processed files.

Re-run the backup once the mount is back. Retention keeps the most recent
snapshot of each day, so a good run today supersedes this one and the next
prune removes it. Nothing was pruned by this run."
    fi

    # One retention pool per repository. restic's default groups snapshots by
    # host and paths together, so editing a dirs.txt starts a fresh pool and
    # strands the old one: its snapshots satisfy keep-last against each other
    # forever, because every keep rule counts snapshots rather than days on the
    # calendar. Each repository here backs up a single host, so host alone is
    # the whole grouping.
    echo "Pruning old snapshots..."
    restic --repo "$repo_path" forget --prune \
        --group-by host \
        --keep-last "$keep_last" \
        --keep-daily "$keep_daily" \
        --keep-weekly "$keep_weekly" \
        --keep-monthly "$keep_monthly" \
        --password-command "$password_command" >/dev/null 2>&1

    # The repository's own size, after this run's prune: what the backup costs at
    # rest, deduplicated and compressed. Nothing in the backup summary implies it
    # — that measures the source tree — and reading it walks the whole index,
    # which is ~15s on a 140 GB repo over sftp. Paid once per run here so that
    # every reader afterwards, the dashboard included, gets it for free.
    repo_size=null
    repo_snapshots=null
    # 2>&1 >file, in that order: stderr into the substitution, stdout into the file.
    if stats_error=$(restic --repo "$repo_path" --password-command "$password_command" \
            stats --mode raw-data --no-lock --json 2>&1 >"$repo_stats_out"); then
        repo_size=$(jq -r '.total_size // empty' <"$repo_stats_out")
        repo_snapshots=$(jq -r '.snapshots_count // empty' <"$repo_stats_out")
    fi
    # A size that could not be read leaves the field out; a guess would be worse
    # than the gap, because every later reader would believe it.
    [[ "$repo_size" =~ ^[0-9]+$ ]] || repo_size=null
    [[ "$repo_snapshots" =~ ^[0-9]+$ ]] || repo_snapshots=null
    if [ "$repo_size" = null ]; then
        echo "Could not read the repository size of $repo_path — the backup itself is
unaffected, but the dashboard will show no size for this repo until a later run
reads one. restic said:
${stats_error:-nothing}" >&2
    fi

    # Determine check arguments based on config
    check_args=""
    check_description="basic"
    if [ "${check_data:-false}" = "true" ]; then
        check_args="--read-data"
        check_description="full"
    elif [ "${check_data:-false}" != "false" ]; then
        check_args="--read-data-subset=$check_data"
        check_description="$check_data of data"
    fi

    # Remove stale locks before check (prune may leave one if interrupted)
    restic --repo "$repo_path" --password-command "$password_command" unlock 2>/dev/null

    # Run repository check, keeping everything restic prints: on a failure that
    # text — read error, hash mismatch, dropped connection — is the only record
    # of what broke.
    echo "Checking repository integrity..."
    check_log=""
    check_interrupted=""
    # Keep check's throwaway cache off tmpfs. It builds a fresh one per run
    # either way, so nothing is carried between runs and the check still reads
    # everything from the repository; the default places it under /tmp, which is
    # tmpfs here. On 2026-09-09 writes into it failed part-way through two runs,
    # and because restic reports a failed cache write as a failed load, both
    # repositories were reported damaged while being intact.
    if restic check --repo "$repo_path" --password-command "$password_command" --cache-dir "$HOME/.cache/restic-check" $check_args >"$check_output" 2>&1; then
        check_status="passed"
    else
        check_log="$log_dir/restic_check_${config_name}_$(date +%Y%m%d_%H%M%S).log"
        cp "$check_output" "$check_log"
        echo "Check log saved to: $check_log"
        # restic 0.19.1 prints "ssh command exited" when its ssh process died
        # under the check; it never reconnects, so every read after that fails
        # and it calls a repository it cannot reach "damaged". Recorded as a
        # check that did not happen: no verdict, and the run stays green.
        if grep -q 'ssh command exited' "$check_output"; then
            check_status="interrupted"
            check_interrupted=$(grep -m1 'subprocess ssh:' "$check_output" || grep -m1 'ssh command exited' "$check_output")
            check_interrupted="${check_interrupted#subprocess ssh: }"
            echo "Check interrupted: $check_interrupted"
        else
            check_status="FAILED"
            backup_success=false
        fi
    fi

    # Where the conf names a host that reads this repository's data back
    # (read_back_host), start that host's <unit>-check (backup/restic_check.sh)
    # now, once every restic command here has let go of the lock: restic check
    # locks the repository exclusively. A host that cannot be reached costs that
    # day's read-back and nothing more; the watchdog bounds how long the check
    # unit may go without a pass.
    read_back=""
    if [ -n "${read_back_host:-}" ]; then
        read_back_unit="$config_name-check"
        if read_back_error=$(ssh -n -o BatchMode=yes -o ConnectTimeout=10 "$read_back_host" \
                systemctl --user start --no-block "$read_back_unit" 2>&1); then
            read_back="started $read_back_unit on $read_back_host"
        else
            read_back="could not start $read_back_unit on $read_back_host: $(tail -1 <<<"$read_back_error")"
        fi
        echo "Read-back: $read_back"
    fi

    # Unreadable files are reported as JSON error lines, but other exit-3 causes
    # (a missing source dir) only show up as plain stderr — so this count can be
    # zero while the run still had warnings. Whoever reads `warnings` has to be
    # able to reach the text, hence the path alongside it.
    warn_count=0
    warning_log=""
    if [ "$had_warnings" = true ]; then
        warn_count=$(grep -c '"message_type":"error"' "$error_log" || true)
        warning_log="$log_dir/restic_warning_${config_name}_$(date +%Y%m%d_%H%M%S).log"
        cat "$error_log" > "$warning_log"
        echo "Warning log saved to: $warning_log"
    fi

    # $ARGS.named collects every --arg/--argjson above into one object, so each
    # field is named once instead of twice.
    stats=$(jq -n \
        --arg snapshot_id "$snapshot_id" \
        --arg check "${check_status,,}" \
        --arg check_scope "$check_description" \
        --arg check_interrupted "$check_interrupted" \
        --argjson duration_s "$backup_duration" \
        --argjson total_files_processed "$total_files_processed" \
        --argjson files_new "$files_new" \
        --argjson files_changed "$files_changed" \
        --argjson files_unmodified "$files_unmodified" \
        --argjson total_bytes_processed "$total_bytes_processed" \
        --argjson data_added "$data_added" \
        --argjson data_added_packed "$data_added_packed" \
        --argjson repo_size "$repo_size" \
        --argjson repo_snapshots "$repo_snapshots" \
        --argjson warnings "$warn_count" \
        --arg warning_log "$warning_log" \
        --arg check_log "$check_log" \
        --arg read_back "$read_back" \
        '$ARGS.named
         | if .warning_log == "" then del(.warning_log) else . end
         | if .read_back == "" then del(.read_back) else . end
         | if .check_log == "" then del(.check_log) else . end
         | if .check == "interrupted" then del(.check, .check_scope) else del(.check_interrupted) end
         | if .repo_size == null then del(.repo_size, .repo_snapshots) else . end
         | if .snapshot_id == "" then del(.snapshot_id) else . end')

    if [ "$backup_success" = true ]; then
        log_run ok --stats "$stats"
    else
        message="❌ Repository integrity check failed!

📦 Snapshot ${snapshot_id} was created successfully
⏱️ Duration: $(format_duration $backup_duration)
📊 Files: $total_files_processed processed
💾 Size: $(format_bytes $data_added) added

⚠️ The $check_description integrity check failed. Last lines:
$(tail -n 40 "$check_log")

Full output attached; local copy: $check_log"

        alert=$(deliver_alert "⚠️ $config_name - Integrity Check Failed" --attach "$check_log" <<<"$message")
        stats=$(jq --arg alert "$alert" '. + {alert: $alert}' <<<"$stats")
        log_run fail --reason "$check_description integrity check failed" --stats "$stats"
    fi

    if [ "$backup_success" = false ]; then
        exit 1
    fi
    exit 0

else
    # Backup failed
    backup_end_time=$(date +%s)
    backup_duration=$((backup_end_time - backup_start_time))

    # Extract error message
    error_message=$(cat "$error_log" 2>/dev/null | head -20)
    if [ -z "$error_message" ]; then
        error_message="Unknown error occurred during backup"
    fi

    # Save error log locally
    local_log_file="$log_dir/restic_error_${config_name}_$(date +%Y%m%d_%H%M%S).log"
    {
        echo "=== BACKUP ERROR LOG ==="
        echo "Config: $config_file"
        echo "Repository: $repo_path"
        echo "Start time: $(date -d @$backup_start_time)"
        echo "Duration: $(format_duration $backup_duration)"
        echo ""
        echo "=== ERROR OUTPUT ==="
        cat "$error_log" 2>/dev/null || echo "No error output captured"
        echo ""
        echo "=== BACKUP OUTPUT ==="
        cat "$backup_output" 2>/dev/null || echo "No backup output captured"
    } > "$local_log_file"
    echo "Error log saved to: $local_log_file"

    alert=$(deliver_alert "❌ $config_name - Backup Failed" --attach "$local_log_file" <<<"Restic backup failed (exit $backup_exit) after $(format_duration $backup_duration).

$error_message

Full log attached; local copy: $local_log_file")
    log_run fail \
        --reason "restic backup exited $backup_exit: $(head -1 <<<"$error_message")" \
        --stats "$(jq -n --argjson duration_s "$backup_duration" \
                        --argjson exit_code "$backup_exit" \
                        --arg error_log "$local_log_file" \
                        --arg alert "$alert" '$ARGS.named')"

    exit 1
fi
