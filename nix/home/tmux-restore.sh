#!/usr/bin/env bash
# Restore the last tmux save, its sessions resumed, unless a server runs.
# Usage: tmux-restore.sh <real-tmux-binary> <resurrect-dir> <columns> <lines>
#
# Reads tmux-resurrect's save format (nix/home/tmux-save.sh), writes every step
# into one command file and sources it, so the tmux side takes a constant
# handful of clients whatever the pane count. It names every target, and never
# switches a client.
#
# What it restores is what this setup uses, less than restore.sh does: no grouped
# sessions, active or alternate session, pane titles, process strategies, or
# resurrect options besides @resurrect-processes; a session's first window comes
# back at base-index, and a pane's contents whenever the save has them. A
# command on the restore list is typed once the pane's saved contents are shown
# (the hook below), not whenever a loop gets to it.
#
# A server that runs while session "0" exists is one a restore is still
# building: this waits for that restore to finish, so its caller never takes a
# session the save is about to bring back.
set -u
tmux=$1 dir=$2 cols=$3 lines=$4
last=$dir/last
lock=tmux-restore

wait_for_restore() {
    "$tmux" has-session -t =0 2>/dev/null || return 0
    timeout 30 "$tmux" wait-for -L "$lock" \; wait-for -U "$lock" && return 0
    # A restore killed before its exit trap leaves session 0 and the lock behind, which would hold up every window.
    echo "tmux-restore: the restore holding session 0 did not finish within 30 s; removed its session 0 and lock" >&2
    "$tmux" kill-session -t =0 \; wait-for -U "$lock" 2>/dev/null
}

if "$tmux" list-sessions &>/dev/null; then
    wait_for_restore
    exit 0
fi

# `last` can name a save without a pane: power loss leaves one of 0 bytes, and a server that died during a save left
# one of a single empty line.
has_panes() { grep -q $'^pane\t' "$1" 2>/dev/null; }
if ! has_panes "$last"; then
    for f in $(ls -t "$dir"/tmux_resurrect_*.txt 2>/dev/null); do
        has_panes "$f" || continue
        ln -sfn "${f##*/}" "$last"
        ts=${f##*/tmux_resurrect_}
        ts=${ts%.txt}
        # The panes' text at that save: the last archive by then, since a save in which no text changed has none.
        text=''
        for archive in "$dir"/pane_contents_*T*.tar.gz; do
            [[ -s $archive && ! $archive > $dir/pane_contents_$ts.tar.gz ]] && text=$archive
        done
        # A link, not a copy: tmux-save hardlinks the two, and cp refuses one file under two names.
        [ -n "$text" ] && ln -f "$text" "$dir/pane_contents.tar.gz"
        echo "tmux-restore: 'last' save had no panes, restored from $ts" >&2
        break
    done
fi
has_panes "$last" || exit 0
# The save this restore types its resumes from, which a save a minute on no longer holds where a resume failed:
# tmux-resume-restored.sh types them again from it.
ln -sfn "$(readlink "$last")" "$dir/restored"

# Session "0" exists only during restore; the save skips while it is present. It
# and the lock come up in one client call, so a server with "0" always has the lock held.
options=$("$tmux" new-session -d -s 0 -x "$cols" -y "$lines" \; wait-for -L "$lock" \; \
    display-message -p -t =0 '#{default-shell}' \; display-message -p -t =0 '#{@resurrect-processes}') || {
    wait_for_restore
    exit 0
}
trap '"$tmux" kill-session -t =0 \; wait-for -U "$lock" 2>/dev/null' EXIT
{ read -r default_shell; read -r processes; } <<<"$options"

contents=$dir/restore/pane_contents
rm -rf "$contents"
mkdir -p "$dir/restore"
[ -f "$dir/pane_contents.tar.gz" ] && gzip -d <"$dir/pane_contents.tar.gz" | tar xf - -C "$dir/restore/"

# The restore list, as restore.sh reads it: resurrect's default_proc_list (its
# scripts/variables.sh), then @resurrect-processes.
eval "restore_list=(vi vim view nvim emacs man less more tail top htop irssi weechat mutt $processes)"
on_restore_list() {
    local proc
    [ -n "$1" ] || return 1
    for proc in "${restore_list[@]}"; do
        if [[ $proc == '~'* ]]; then
            [[ $1 =~ (${proc#\~}) ]] && return 0
        else
            [[ $1 =~ ^${proc}( |$) ]] && return 0
        fi
    done
    return 1
}

# tq <var> <string>: <var> = <string> quoted for a tmux command file.
tq() { printf -v "$1" "'%s'" "${2//\'/\'\\\'\'}"; }

# The save's lines by kind. A field may be empty, which tab as IFS would merge away.
u=$'\x1f'
panes=() windows=()
while IFS= read -r line; do
    case $line in
        pane$'\t'*) panes+=("${line//$'\t'/$u}") ;;
        window$'\t'*) windows+=("${line//$'\t'/$u}") ;;
    esac
done <"$last"

cmds=$dir/restore/commands.tmux
exec 3>"$cmds"
emit() { printf '%s\n' "$*" >&3; }

# Panes, in the save's order: the first of a session makes it, the first of a window makes that.
window_now='' session_now=''
for line in "${panes[@]}"; do
    IFS=$u read -r _ sess win _ _ pidx _ path _ _ cmd <<<"$line"
    path=${path#:} cmd=${cmd#:}
    # tmux-save.sh escapes a path's first space.
    tq cwd "${path/\\ / }"
    tq target "$sess:$win"
    file=$contents/pane-$sess:$win.$pidx
    start=''
    [ -f "$file" ] && printf -v start 'cat %q; ' "$file"
    resume=''
    on_restore_list "$cmd" && resume=1
    # The hook types the command once the pane says its contents are shown, with
    # an OSC 133 prompt mark: typed before, the tty would echo it above them.
    [ -n "$resume" ] && start+="printf '\\033]133;A\\033\\\\'; "
    run=''
    [ -n "$start" ] && tq run "${start}exec $default_shell"
    if [ "$sess" != "$session_now" ]; then
        tq s "$sess"
        emit new-session -d -s "$s" -x "$cols" -y "$lines" -c "$cwd" "$run"
    elif [ "$win" != "$window_now" ]; then
        emit new-window -d -t "$target" -c "$cwd" "$run"
    else
        # Tiled after each split, so a window takes as many panes as fit at all.
        emit split-window -t "$target" -c "$cwd" "$run" \; select-layout -t "$target" tiled
    fi
    session_now=$sess window_now=$win
    if [ -n "$resume" ]; then
        tq pane "$sess:$win.$pidx"
        tq typed "$cmd"
        emit set-hook -p -t "$pane" pane-shell-prompt "{ set-hook -pu pane-shell-prompt ; send-keys -l $typed ; send-keys Enter }"
    fi
done

# Windows: layout, name, then which pane and which windows are active.
alternates=() actives=()
for line in "${windows[@]}"; do
    IFS=$u read -r _ sess win name _ flags layout auto <<<"$line"
    tq target "$sess:$win"
    tq l "$layout"
    tq n "${name#:}"
    emit select-layout -t "$target" "$l"
    emit rename-window -t "$target" "$n"
    if [ "$auto" = : ]; then
        emit set-option -w -u -t "$target" automatic-rename
    else
        emit set-option -w -t "$target" automatic-rename "$auto"
    fi
    [[ $flags == *-* ]] && alternates+=("$target")
    [[ $flags == *'*'* ]] && actives+=("$target")
done
for line in "${panes[@]}"; do
    IFS=$u read -r _ sess win _ wflags pidx _ _ pact _ <<<"$line"
    [ "$pact" = 1 ] || continue
    tq pane "$sess:$win.$pidx"
    emit select-pane -t "$pane"
    [[ $wflags == *Z* ]] && emit resize-pane -Z -t "$pane"
done
for target in "${alternates[@]}" "${actives[@]}"; do
    emit select-window -t "$target"
done
exec 3>&-

"$tmux" source-file "$cmds"
