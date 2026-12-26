# Clears what dispatched work leaves in this worker user's home and nothing else clears, and prints a line per thing.
#
# worker-leftovers [--dry-run]    --dry-run removes nothing and says what would go
#
#   uv environments   a script's environment no program has opened for 3 days and no process has open
#   docker images     one neither tagged nor pulled for 7 days, unless a container uses it
#   checkouts         a dispatched run's, once it ended 7 days ago and its base branch on this host
#                     holds every commit of it; `dispatch-ctl cleanup` removes it, and refuses over
#                     an uncommitted change
#
# Exit 1: the images or the environments could not be read or removed (named on stderr); the rest ran.
#
# Example: worker-leftovers --dry-run | grep checkout
#
# Env: UV_CACHE_DIR, DOCKER_HOST, and DISPATCH_STATE, dispatch's scratch directories (default
# ~/.local/state/dispatch).

dry='' failed=0
case ${1:-} in
    "") ;;
    --dry-run) dry=1 ;;
    -h | --help) sed -n '/^# Clears/,/^$/s/^# \{0,1\}//p' "$0"; exit 0 ;;
    *) echo "worker-leftovers: unknown argument $1 (--help lists what it takes)" >&2; exit 2 ;;
esac

problem() { echo "worker-leftovers: $1" >&2; failed=1; }
removed() { if [ -n "$dry" ]; then echo "would remove $1"; else echo "removed $1"; fi; }

uv_environments() {
    local cache=${UV_CACHE_DIR:-$HOME/.cache/uv} old open
    local envs=$cache/environments-v2 trash=$cache/worker-leftovers-trash
    [ -d "$envs" ] || return 0
    # Python reads pyvenv.cfg at every start, and relatime records a read at most 24 hours late.
    old=$(find "$envs" -ignore_readdir_race -mindepth 2 -maxdepth 2 -name pyvenv.cfg -atime +2 -printf '%h\n' | sed 's|.*/||' | sort) ||
        { problem "$envs could not be read whole, so its environments stay"; return; }
    # After the find, so a program started meanwhile is seen.
    open=$(cat /proc/[0-9]*/{cmdline,environ,maps} 2>/dev/null | grep -aoE 'environments-v2/[^/[:space:][:cntrl:]]+' | sed 's|.*/||' | sort -u || true)
    old=$(comm -23 <(echo "$old") <(echo "$open"))
    if [ -n "$old" ] && [ -z "$dry" ]; then
        # Renamed first: deleting takes minutes, in which uv would find an environment half gone.
        if ! { mkdir -p "$trash" && (cd "$envs" && xargs -d '\n' mv -t "$trash" -- <<<"$old"); }; then
            problem "not every uv environment could be moved to $trash"
            return
        fi
    fi
    [ -z "$old" ] || removed "$(wc -l <<<"$old") uv environments"
    # Without an old one too: a run cut off while deleting left the rest here.
    [ -n "$dry" ] || rm -rf "$trash" || problem "$trash could not be deleted"
}

docker_images() {
    local before images tagged id refs
    before=$(date -u -d '7 days ago' +%FT%T)
    images=$(docker image ls --quiet --no-trunc | sort -u) || { problem "docker does not answer, so its images stay"; return; }
    [ -n "$images" ] || return 0
    # An image built from cache alone keeps its old creation time; only the tag's time is new.
    while IFS=$'\t' read -r tagged id refs; do
        # Docker's older image store records no time for a pull, which reads as year 1.
        [[ $tagged < $before && $tagged != 0001-* ]] || continue
        [ -z "$(docker ps --all --quiet --filter "ancestor=$id")" ] || continue
        # A digest goes with the image's last tag, and docker fails on one it no longer knows.
        refs=$(tr ' ' '\n' <<<"$refs" | grep -v @ | xargs) || true
        # shellcheck disable=SC2086 # one word per tag
        if [ -n "$dry" ] || docker image rm ${refs:-$id} >/dev/null; then
            removed "image ${refs:-$id}"
        else
            problem "docker kept the image ${refs:-$id}"
        fi
    done < <(xargs docker image inspect --format $'{{.Metadata.LastTagTime}}\t{{.Id}}\t{{join .RepoTags " "}}' <<<"$images")
}

# Whether <base> in <git dir> holds the ticket's branch and what its worktree has checked out.
merged() { # <git dir> <branch> <base> <worktree>
    local head
    head=$(git -C "$4" rev-parse --verify --quiet HEAD) &&
        git -C "$1" merge-base --is-ancestor "$head" "$3" 2>/dev/null &&
        git -C "$1" merge-base --is-ancestor "refs/heads/$2" "$3" 2>/dev/null
}

checkouts() {
    local scratch name state run slug repo worktrees worktree dir from at
    for scratch in "${DISPATCH_STATE:-$HOME/.local/state/dispatch}"/*/; do
        scratch=${scratch%/}
        [ -s "$scratch/manifest" ] || continue
        # One staged before its --help says that its cleanup refuses over uncommitted work.
        grep -q '^#.*an uncommitted change' "$scratch/dispatch-ctl" || { echo "kept the checkouts of $scratch: its dispatch-ctl may delete uncommitted work"; continue; }
        cfg() { sed -n "s/^$1=//p" "$scratch/config"; }
        repo=$(cfg repo) worktrees=$(cfg worktrees)
        while read -r name state run _; do
            [ "$state" != running ] || continue
            run=${run#run=} slug=${name#"dispatch-$repo-"}
            worktree=$worktrees/$repo-$slug
            [ -z "$(find "$scratch" -maxdepth 1 -name "$run.*" -mtime -7)" ] || continue
            while IFS=$'\t' read -r dir from at; do
                merged "$dir" "ticket/$slug" "$from" "$at" || continue 2
            done < <(
                printf '%s\t%s\t%s\n' "$(cfg git)" "$(cfg base)" "$worktree" "$(cfg agent)" "$(cfg agentbase)" "$worktree/agent"
                [ ! -f "$scratch/repos-$slug" ] || cut -f2- "$scratch/repos-$slug"
            )
            if [ -n "$dry" ] || bash "$scratch/dispatch-ctl" cleanup "$slug" </dev/null >/dev/null; then
                removed "checkout $worktree"
            else
                echo "kept $worktree, for the reason dispatch-ctl gives on stderr"
            fi
        done < <(bash "$scratch/dispatch-ctl" probe </dev/null)
    done
}

uv_environments
docker_images
checkouts
exit "$failed"
