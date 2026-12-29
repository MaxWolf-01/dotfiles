#!/usr/bin/env bash
# Copy Jarvis's restic repository from rsync.net to ~/data/restic/jarvis, as
# the ciphertext it is: no password is asked for, and none is needed here.
#
# Usage: jarvis_repo_copy.sh [--help]
#
# The login (`jarvis-repo` in nix/home/common.nix) runs one fixed rsync, which
# sends that one directory and nothing else. The copy only ever grows: what is deleted or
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
# The login's forced command on rsync.net is the server's half of exactly this call, SEND in bin/rsyncnet-keys:
# an option that changes that half (`rsync -vv` prints it) has to change there too, and be installed.
pull=(rsync -rt jarvis-repo:)
to=$HOME/data/restic/jarvis
# What a run fetched waits here until it is known to be whole; a run cut off leaves it, and the next one goes on.
incoming=$to.incoming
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
fetch() { # fetch FILTER...: what the copy lacks or holds differently
    "${pull[@]}" --compare-dest="$to" "$@" "$incoming/" 2>"$work/err" ||
        fail "copying from rsync.net failed: $(grep -v '^rsync' "$work/err" | tail -1) $(tail -1 "$work/err")"
}
# rsync writes a file under a name with a leading dot first, which a run cut off leaves behind.
whole() { # whole ROOT DIR...
    local damaged root=$1; shift
    (cd "$root" && mkdir -p "$@" && find "$@" -type f ! -name '.*' -printf '%f  %p\n') >"$work/names"
    [ -s "$work/names" ] || return 0
    (cd "$root" && sha256sum --check --quiet "$work/names") >"$work/err" 2>&1 && return
    damaged=$(sed -n 's/: FAILED$//p' "$work/err")
    [ -z "$damaged" ] || (cd "$root" && xargs -d '\n' rm -f -- <<<"$damaged")
    fail "a file of the copy was not what its name says, so it was removed: $(head -1 "$work/err")"
}

start=$(date +%s)
# The dataset the cold disks carry; without it the copy would land on the system disk.
mountpoint -q "${to%/*}" || fail "${to%/*} is not mounted"
mkdir -p "$to" "$incoming"
# The index and the snapshots before the data: everything they refer to was uploaded before them.
fetch --include='/index/***' --include='/snapshots/***' --exclude='*'
fetch --exclude=/locks --exclude=/index --exclude=/snapshots
whole "$incoming" data index keys snapshots
# In the other order here, so that a snapshot is in the copy only with all it refers to.
for part in config keys data index snapshots; do
    [ -e "$incoming/$part" ] || continue
    while IFS= read -r -d '' file; do
        if [ ! -e "$to/$file" ]; then
            mkdir -p "$(dirname "$to/$file")" && mv "$incoming/$file" "$to/$file"
        elif ! cmp -s "$incoming/$file" "$to/$file"; then
            rm -f "$incoming/$file"
            fail "rsync.net holds another version of $file, which is here already and stays as it is"
        fi
    done < <(cd "$incoming" && find "$part" -type f ! -name '.*' -print0)
done
rm -rf "$incoming"
whole "$to" data index keys snapshots

newest=$(find "$to/snapshots" -type f ! -name '.*' -printf '%T@\n' | sort -n | tail -1)
age=$(( ($(date +%s) - ${newest%.*}) / 3600 ))
[ "$age" -le "$MAX_AGE_HOURS" ] ||
    fail "Jarvis's newest snapshot is $((age / 24)) days old, so his backup has stopped: ssh jarvis journalctl -u jarvis-backup (a touch), or pc has not been unlocked since its last boot (hosts unlock pc)"
log_run ok --stats "$(jq -n --argjson duration_s $(($(date +%s) - start)) \
    --argjson repo_snapshots "$(find "$to/snapshots" -type f ! -name '.*' | wc -l)" \
    --argjson repo_size "$(du -sb "$to" | cut -f1)" '$ARGS.named')"
