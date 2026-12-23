#!/usr/bin/env bash
# Copy Jarvis's restic repository from rsync.net to ~/data/restic/jarvis, as
# the ciphertext it is: no password is asked for, and none is needed here.
#
# Usage: jarvis_repo_copy.sh [--help]
#
# The login (`jarvis-repo` in nix/home/common.nix) may read that one directory
# over sftp and nothing else. The copy only ever grows: what is deleted or
# overwritten on rsync.net stays here as it was.
#
# Restic names a file by its SHA-256, so the copy is checked without the
# password, and a snapshot is copied only once all it can refer to is here and
# whole. A file that arrives damaged is removed, and the next run fetches it
# again. What restores from the copy: secrets/backup/README.md, Jarvis.
#
# Appends the run's outcome to ~/logs/runs/jarvis-repo-copy.jsonl (bin/run-log).
# `ok` also says that Jarvis is still backing himself up: a newest snapshot older
# than 2 days is a fail. overdue-check alerts from that log, so a push that
# stops and a copy that stops are both reported.
set -euo pipefail
case ${1:-} in -h|--help) awk 'NR>1 && !/^#/{exit} NR>1{sub(/^# ?/,""); print}' "$0"; exit 0 ;; esac

UNIT=jarvis-repo-copy
MAX_AGE_HOURS=48
from=':sftp,ssh="ssh jarvis-repo",shell_type=none,disable_hashcheck=true:'
to=$HOME/data/restic/jarvis
run_log="$(cd "$(dirname "$(readlink -f "$0")")/../bin" && pwd)/run-log"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# A record that cannot be written decides nothing about the copy.
log_run() {
    "$run_log" "$UNIT" "$@" || true
}
fail() {
    echo "$UNIT: $1" >&2
    log_run fail --reason "$1"
    exit 1
}
# --immutable: a file already here that rsync.net holds differently is an error, never an update.
copy() {
    rclone --config "" copy --immutable "$@" "$from" "$to" 2>"$work/err" ||
        fail "copying from rsync.net failed: $(tail -1 "$work/err")"
}
# rclone writes a file under a .partial name first, and a run cut off leaves that behind.
whole() {
    local damaged
    (cd "$to" && find "$@" -type f ! -name '*.partial' -printf '%f  %p\n' | sha256sum --check --quiet) >"$work/err" 2>&1 && return
    damaged=$(sed -n 's/: FAILED$//p' "$work/err")
    [ -z "$damaged" ] || (cd "$to" && xargs -d '\n' rm -f -- <<<"$damaged")
    fail "a file of the copy was not what its name says, so it was removed: $(head -1 "$work/err")"
}

start=$(date +%s)
# The dataset the cold disks carry; without it the copy would land on the system disk.
mountpoint -q "${to%/*}" || fail "${to%/*} is not mounted"
# Asked of ssh itself first, since rclone does not pass its reason on.
ssh jarvis-repo </dev/null >/dev/null 2>"$work/err" || fail "rsync.net could not be reached: $(tail -1 "$work/err")"
# Named before the data is copied: everything these refer to was uploaded before them.
rclone --config "" lsf -R --files-only --include '/{index,snapshots}/**' "$from" >"$work/named" 2>"$work/err" ||
    fail "rsync.net could not be read: $(tail -1 "$work/err")"
grep '^index/' "$work/named" >"$work/index" || fail "the repository on rsync.net has no index"
grep '^snapshots/' "$work/named" >"$work/snapshots" || fail "the repository on rsync.net has no snapshot"

copy --exclude '/{locks,index,snapshots}/**'
copy --files-from "$work/index"
whole data index keys
copy --files-from "$work/snapshots"
whole snapshots

newest=$(find "$to/snapshots" -type f ! -name '*.partial' -printf '%T@\n' | sort -n | tail -1)
age=$(( ($(date +%s) - ${newest%.*}) / 3600 ))
[ "$age" -le "$MAX_AGE_HOURS" ] ||
    fail "Jarvis's newest snapshot is $((age / 24)) days old, so his backup has stopped: ssh jarvis journalctl -u jarvis-backup (a touch), or pc has not been unlocked since its last boot (hosts unlock pc)"
log_run ok --stats "$(jq -n --argjson duration_s $(($(date +%s) - start)) \
    --argjson repo_snapshots "$(find "$to/snapshots" -type f ! -name '*.partial' | wc -l)" \
    --argjson repo_size "$(du -sb "$to" | cut -f1)" '$ARGS.named')"
