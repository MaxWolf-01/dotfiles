# shellcheck shell=bash
# What a prune keeps, as `restic forget` flags in $retention, from the keep_within* durations of the config sourced
# before this file. Sourced by restic_backup.sh, which prunes the copies on pc and xmg19 after each run, and by
# bin/restic-prune, which prunes the repositories on rsync.net.
#
# By host alone: grouped by paths too, restic's default, an edited dirs.txt starts a second pool, and the first one's
# snapshots stay forever.
# shellcheck disable=SC2034
retention=(--group-by host --keep-within "$keep_within" --keep-within-daily "$keep_within_daily"
    --keep-within-weekly "$keep_within_weekly" --keep-within-monthly "$keep_within_monthly")
