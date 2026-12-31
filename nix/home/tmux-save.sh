#!/usr/bin/env bash
# Save every tmux session in tmux-resurrect's format, which tmux-restore.sh
# (and resurrect's own restore.sh) brings back.
#
# Usage: tmux-save.sh <real-tmux-binary> <resurrect-dir>
#
# Replaces resurrect's save.sh, which costs ~6 s of CPU a save: it starts ~1,800
# processes, a handful of tmux clients and a ps per pane, where this starts
# about ten whatever the pane count. It also re-captures only the panes whose
# window has had output since the previous save. tmux stamps window_activity on
# every byte a pane emits, so a pane is skipped only when its window has been
# silent since the second the previous save started and its size, cursor,
# history and pane id are unchanged. Unchanged pane files stay in save/ between
# saves, and a new archive is written only when they differ from what the newest
# one holds.
#
# Each new archive is renamed into place, never written through, and hardlinked
# as pane_contents_<time>.tar.gz beside the state file of the same time. Every
# writer of the archive has to do the same, or it rewrites the history copy.
#
# Where the output deliberately differs from save.sh's:
# - a pane's full command comes from one `ps` for all panes, matched on the
#   exact parent pid, first child only; save.sh greps a pid prefix, which can
#   pick an unrelated process and write several lines into the state file.
# - a pane path keeps runs of spaces; save.sh word-splits it. Both escape only
#   the first space.
# - a `job`'s session (named job-<name>) is not saved: a restore cannot bring
#   back its command, only an empty shell nothing would close, and the job's
#   log holds its output whole (job --help).
# - resurrect's save hooks are not run, and its old-save pruning is left to the
#   caller.
# - a pane running a session of a base harness is saved with the command that
#   resumes it, as mx's adapters give it (live-sessions --help), so the restore
#   brings the session back rather than a fresh one. `: session <id>;` before
#   it, which the shell passes over, marks the command as a resume to
#   tmux-restore.sh and tmux-resume-restored.sh.
#   It resumes nothing once the session's transcript has a release beside it
#   (container-hub --help): the session is another host's by then, and a
#   save taken before the release would otherwise resume it here at boot.
set -u

tmux=$1
dir=$2
d=$'\t'
u=$'\x1f'  # field separator for tmux formats: tab is IFS whitespace and would collapse empty fields
printf -v ts '%(%Y%m%dT%H%M%S)T' -1
started=$EPOCHSECONDS
state=$dir/tmux_resurrect_$ts.txt
stage=$dir/save/pane_contents
fingerprints=$dir/save/fingerprints
cmds=$dir/save/commands.tmux
mkdir -p "$stage"

# tq <var> <string>: <var> = <string> quoted for a tmux command file (single
# quotes, each ' closed, escaped, reopened). Into a variable, since $(…) forks.
tq() { printf -v "$1" "'%s'" "${2//\'/\'\\\'\'}"; }
target='' file=''

# A pane's full command: the first process whose parent is the pane's shell.
declare -A fullcmd=() firstpid=()
while read -r ppid pid args; do
    [[ -v fullcmd[$ppid] ]] || fullcmd[$ppid]=$args firstpid[$ppid]=$pid
done < <(ps -a -o ppid= -o pid= -o args=)

# The command that resumes each running session someone sits at, by its pid. Where
# mx is missing, a session's pane keeps its own command.
# Where mx fails to list them, or is missing under a last state that has their
# resumes, nothing is saved, so that state stays the one a restore reads.
declare -A resume=()
listed='[]'
if adapters=$(mx-adapters); then
    listed=$(python3 "$adapters/live-sessions" --released .release.json) || { echo "tmux-save: the running sessions could not be listed; the last save stands" >&2; exit 1; }
elif grep -q "^pane$d.*$d:: session " "$dir/last" 2>/dev/null; then
    echo "tmux-save: the last save has sessions to resume, which only mx can list; it stands until mx is back or $dir/last is removed" >&2
    exit 1
fi
while IFS=$d read -r pid id restore; do
    resume[$pid]=": session $id; $restore"
done < <(jq -r '.[] | select(.interactive) | "\(.pid)\t\(.id)\t\(.restore)"' <<<"$listed")

# Grouped sessions: the first session of a group is the original and is saved
# like any other; each later one becomes a grouped_session line pointing at it.
grouped=$d
grouped_lines=()
group_now=""
original=""
while IFS=$u read -r is_grouped group _ name; do
    [ "$is_grouped" = 1 ] || continue
    if [ "$group" != "$group_now" ]; then
        original=$name group_now=$group
        continue
    fi
    active="" alternate=""
    while read -r flags idx; do
        [[ $flags == *'*'* ]] && active=$idx
        [[ $flags == *'-'* ]] && alternate=$idx
    done < <("$tmux" list-windows -t "$name" -F '#{window_flags} #{window_index}')
    grouped_lines+=("grouped_session${d}${name}${d}${original}${d}:${alternate}${d}:${active}")
    grouped+="$name$d"
done < <("$tmux" list-sessions -F "#{session_grouped}$u#{session_group}$u#{session_id}$u#{session_name}" | sort)
is_grouped() { [[ $grouped == *"$d$1$d"* ]]; }

# Panes: one list-panes carries both the state-file fields and the fingerprint.
pane_lines=()
pane_keys=()
declare -A fp=() hist_cy=()
while IFS=$u read -r sess win wact wflags pidx title path pact pcmd ppid hist hbytes cx cy pw ph activity alt pane_id; do
    is_grouped "$sess" && continue
    [[ $sess == job-* ]] && continue
    key="$sess:$win.$pidx"
    pane_keys+=("$key")
    fp[$key]="$pane_id $hist $hbytes $cx $cy $pw $ph $alt $activity"
    hist_cy[$key]="$hist $cy"
    path=${path/ /\\ }
    cmd=${fullcmd[$ppid]-}
    child=${firstpid[$ppid]-0}
    [[ -v resume[$child] ]] && cmd=${resume[$child]}
    pane_lines+=("pane${d}${sess}${d}${win}${d}${wact}${d}:${wflags}${d}${pidx}${d}${title}${d}:${path}${d}${pact}${d}${pcmd}${d}:${cmd}")
done < <("$tmux" list-panes -a -F "#{session_name}$u#{window_index}$u#{window_active}$u#{window_flags}$u#{pane_index}$u#{pane_title}$u#{pane_current_path}$u#{pane_active}$u#{pane_current_command}$u#{pane_pid}$u#{history_size}$u#{history_bytes}$u#{cursor_x}$u#{cursor_y}$u#{pane_width}$u#{pane_height}$u#{window_activity}$u#{alternate_on}$u#{pane_id}")

# Windows: one list-windows, and every window's own automatic-rename in one
# client call. Each window's answer is followed by a line holding one tab, so
# an unset option (no output) still has its place.
windows=()
while IFS= read -r line; do
    IFS=$u read -r sess _ <<<"$line"
    is_grouped "$sess" || [[ $sess == job-* ]] || windows+=("$line")
done < <("$tmux" list-windows -a -F "#{session_name}$u#{window_index}$u:#{window_name}$u#{window_active}$u:#{window_flags}$u#{window_layout}")
: >"$cmds"
for line in "${windows[@]}"; do
    IFS=$u read -r sess win _ <<<"$line"
    tq target "$sess:$win"
    printf "show-options -w -t %s -qv automatic-rename\ndisplay-message -p '%s'\n" "$target" "$d" >>"$cmds"
done
auto_rename=()
value=""
while IFS= read -r line; do
    if [ "$line" = "$d" ]; then auto_rename+=("${value:-:}") value=""; else value=$line; fi
done < <(((${#windows[@]})) && "$tmux" source-file "$cmds")
window_lines=()
for i in "${!windows[@]}"; do
    window_lines+=("window${d}${windows[i]//$u/$d}${d}${auto_rename[i]-:}")
done

# A server that holds nothing but jobs has nothing to save.
((${#pane_lines[@]})) || ! "$tmux" has-session 2>/dev/null || exit 0

state_line=$("$tmux" display-message -p "state${d}#{client_session}${d}#{client_last_session}")

# Pane contents. The fingerprints file holds the previous save's start time,
# then one line per pane: key, fingerprint, and "empty" for a pane without
# content (it has no file to show it was captured).
declare -A prev=() was_empty=()
prev_started=0
if [ -f "$fingerprints" ]; then
    {
        read -r prev_started
        while IFS=$d read -r key value mark; do
            prev[$key]=$value
            [ "$mark" = empty ] && was_empty[$key]=1
        done
    } <"$fingerprints"
fi

captured=()
declare -A empty=()
: >"$cmds"
for key in "${pane_keys[@]}"; do
    if [ "${prev[$key]-}" = "${fp[$key]}" ] && [[ -f "$stage/pane-$key" || -v was_empty[$key] ]] \
        && ((${fp[$key]##* } < prev_started)); then
        [[ -v was_empty[$key] ]] && empty[$key]=1
        continue
    fi
    captured+=("$key")
    tq target "$key"
    tq file "$stage/pane-$key"
    printf 'capture-pane -eJ -S - -t %s -b tmux-save\nsave-buffer -b tmux-save %s\ndelete-buffer -b tmux-save\n' \
        "$target" "$file" >>"$cmds"
done
((${#captured[@]})) && "$tmux" source-file "$cmds"

# A server that dies during the save answers with nothing or with a part, so nothing it said is written before this.
if ! "$tmux" has-session 2>/dev/null; then
    echo "tmux-save: the tmux server ended during the save; the save before it stays the last. An out-of-memory kill would show in journalctl -k." >&2
    exit 1
fi

{
    ((${#grouped_lines[@]})) && printf '%s\n' "${grouped_lines[@]}"
    printf '%s\n' "${pane_lines[@]}" "${window_lines[@]}" "$state_line"
} >"$state"
# A save in the same second as the previous one writes the very file `last`
# names, which cmp would find equal to itself and delete.
if ! [[ $state -ef $dir/last ]] && cmp -s "$state" "$dir/last"; then
    rm "$state"
else
    ln -fs "${state##*/}" "$dir/last"
fi

# Trim trailing empty lines as save.sh does, and drop the file of a pane with
# no content: save.sh keeps a pane only if it has history, its cursor is below
# the first line, or its screen has more than one non-empty line (counted here
# with colour codes stripped, since this capture keeps them). A pane holds up to
# 50,000 lines, so this works on an array of lines: a pattern trimmed off the
# end of one long string retries at every position and takes minutes. The strip
# runs in sed: bash's own pattern substitution is worse than quadratic in the
# codes on a line, and one screen of a full-screen TUI took 10 s a save.
for key in "${captured[@]}"; do
    f="$stage/pane-$key"
    lines=()
    [ -f "$f" ] && mapfile -t lines <"$f"
    last=$((${#lines[@]} - 1))
    while ((last >= 0)) && [ -z "${lines[last]}" ]; do last=$((last - 1)); done
    read -r hist cy <<<"${hist_cy[$key]}"
    if [ "$hist" -eq 0 ] && [ "$cy" -eq 0 ]; then
        nonempty=$(printf '%s\n' "${lines[@]:0:last+1}" | sed 's/\x1b\[[0-9;:]*m//g; /^$/d' | wc -l)
        if [ "$nonempty" -le 1 ]; then
            empty[$key]=1
            rm -f "$f"
            continue
        fi
    fi
    printf '%s\n' "${lines[@]:0:last+1}" >"$f"
done

# Files of panes that no longer exist.
declare -A live=()
for key in "${pane_keys[@]}"; do live[$key]=1; done
for f in "$stage"/pane-*; do
    [ -e "$f" ] || continue
    [[ -v live[${f#"$stage/pane-"}] ]] || rm -f "$f"
done

{
    echo "$started"
    for key in "${pane_keys[@]}"; do
        printf '%s\t%s\t%s\n' "$key" "${fp[$key]}" "${empty[$key]+empty}"
    done
} >"$fingerprints"

# Only names and text go in, so equal panes make equal bytes.
panes_tar() { tar cf - --sort=name --mtime=@0 -C "$dir/save" ./pane_contents/; }

# Compared with the archive, not with the pane files of the save before: that save may have been cut off, or its disk
# full, between writing the one and the other.
newest=$dir/pane_contents.tar.gz
cmp -s <(gzip -dc "$newest" 2>/dev/null) <(panes_tar) && exit 0
set -o pipefail
# The archive under its time first: a save cut off between the two leaves $newest old, and the next one writes both.
if ! { panes_tar | gzip >"$newest.tmp" && ln -f "$newest.tmp" "$dir/pane_contents_$ts.tar.gz" && mv "$newest.tmp" "$newest"; }; then
    rm -f "$newest.tmp"
    echo "tmux-save: the panes' text could not be archived; $newest stays as the save before left it, and the next save tries again. Check the space left: df -h $dir" >&2
    exit 1
fi
