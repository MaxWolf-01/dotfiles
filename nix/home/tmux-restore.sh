#!/usr/bin/env bash
# Restore the last tmux save, its Claude Code sessions resumed, unless a server runs.
# Usage: tmux-restore.sh <real-tmux-binary> <resurrect-dir> <columns> <lines>
#
# Reads tmux-resurrect's save format (nix/home/tmux-save.sh), writes every step
# into one command file and sources it, so the tmux side takes a constant
# handful of clients whatever the pane count. It names every target, and never
# switches a client.
#
# Where it deliberately differs from restore.sh:
# - a pane whose command is on the restore list has that command typed once its
#   saved contents are shown (the hook below), not whenever the loop gets to it.
# - process strategies (@resurrect-strategy-*) and inline strategies (`->`) are
#   not supported: a matching command is typed as it was saved.
# - a saved session named "0" is not restored: "0" is this restore's own.
# - resurrect's restore hooks are not run.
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

# Power loss can leave `last` naming a save that was never flushed (0 bytes).
if [ ! -s "$last" ]; then
    for f in $(ls -t "$dir"/tmux_resurrect_*.txt 2>/dev/null); do
        [ -s "$f" ] || continue
        ln -sfn "${f##*/}" "$last"
        ts=${f##*/tmux_resurrect_}
        ts=${ts%.txt}
        # A link, not a copy: tmux-save hardlinks the two, and cp refuses one file under two names.
        [ -s "$dir/pane_contents_$ts.tar.gz" ] && ln -f "$dir/pane_contents_$ts.tar.gz" "$dir/pane_contents.tar.gz"
        echo "tmux-restore: 'last' save was empty/missing, restored from $ts" >&2
        break
    done
fi
[ -s "$last" ] || exit 0
# The save this restore types its resumes from, which a save a minute on no longer holds where a resume failed:
# tmux-resume-restored.sh types them again from it.
ln -sfn "$(readlink "$last")" "$dir/restored"

# Session "0" exists only during restore; the save skips while it is present. It
# and the lock come up in one client call, so a server with "0" always has the lock held.
u=$'\x1f'
options=$("$tmux" new-session -d -s 0 -x "$cols" -y "$lines" \; wait-for -L "$lock" \; \
    display-message -p -t =0 "#{base-index}$u#{default-command}$u#{default-shell}$u#{@resurrect-capture-pane-contents}$u#{@resurrect-processes}$u#{@resurrect-default-processes}") || {
    wait_for_restore
    exit 0
}
trap '"$tmux" kill-session -t =0 \; wait-for -U "$lock" 2>/dev/null' EXIT
IFS=$u read -r base_index default_command default_shell capture processes default_processes <<<"$options"

# What a pane runs after its saved contents, as restore.sh starts it.
if [ -z "$default_command" ]; then
    default_command=$default_shell
    [ "${default_shell##*/}" = bash ] && default_command="-l $default_shell"
fi

contents=$dir/restore/pane_contents
rm -rf "$contents"
mkdir -p "$dir/restore"
if [ "$capture" = on ] && [ -f "$dir/pane_contents.tar.gz" ]; then
    gzip -d <"$dir/pane_contents.tar.gz" | tar xf - -C "$dir/restore/"
fi

# The restore list, as restore.sh reads it: the defaults, then @resurrect-processes.
# The defaults are resurrect's default_proc_list (scripts/variables.sh).
[ -n "$default_processes" ] || default_processes='vi vim view nvim emacs man less more tail top htop irssi weechat mutt'
eval "restore_list=($default_processes $processes)"
on_restore_list() {
    local proc
    [ -n "$1" ] || return 1
    [ "$processes" = false ] && return 1
    [ "$processes" = :all: ] && return 0
    for proc in "${restore_list[@]}"; do
        proc=${proc%%->*}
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
# unescape <var>: undo the backslash escapes of the save, as `read` without -r does in restore.sh.
unescape() { IFS= read "$1" <<<"${!1}"; }

# The save's lines by kind. A field may be empty, which tab as IFS would merge away.
panes=() windows=() grouped=() state_session='' state_last=''
while IFS= read -r line; do
    case $line in
        pane$'\t'*) panes+=("${line//$'\t'/$u}") ;;
        window$'\t'*) windows+=("${line//$'\t'/$u}") ;;
        grouped_session$'\t'*) grouped+=("${line//$'\t'/$u}") ;;
        state$'\t'*) IFS=$u read -r _ state_session state_last <<<"${line//$'\t'/$u}" ;;
    esac
done <"$last"

# An untargeted client takes the session most recently created, so the saved
# alternate session is created second to last and the active one last.
rank() {
    if [ "$1" = "$state_session" ]; then r=2
    elif [ "$1" = "$state_last" ]; then r=1
    else r=0; fi
}

# Each session's commands, collected in the save's order and written in order of rank.
sessions=()
declare -A block=()
window_now='' session_now=''
for line in "${panes[@]}"; do
    IFS=$u read -r _ sess win _ _ pidx title path _ _ cmd <<<"$line"
    [ "$sess" = 0 ] && continue
    path=${path#:} cmd=${cmd#:}
    unescape path
    unescape title
    path=${path/#\~/$HOME}
    tq target "$sess:$win"
    tq pane "$sess:$win.$pidx"
    tq cwd "$path"
    file=$contents/pane-$sess:$win.$pidx
    start=''
    [ -f "$file" ] && printf -v start 'cat %q; ' "$file"
    resume=''
    on_restore_list "$cmd" && resume=1
    # The hook types the command once the pane says its contents are shown, with
    # an OSC 133 prompt mark: typed before, the tty would echo it above them.
    [ -n "$resume" ] && start+="printf '\\033]133;A\\033\\\\'; "
    shell=''
    [ -n "$start" ] && tq shell "${start}exec $default_command" && shell=" $shell"
    if [ "$sess" != "$session_now" ]; then
        sessions+=("$sess")
        tq s "$sess"
        tq first "$sess:$base_index"
        block[$sess]="new-session -d -s $s -x $cols -y $lines -c $cwd$shell"$'\n'
        [ "$win" = "$base_index" ] || block[$sess]+="move-window -s $first -t $target"$'\n'
    elif [ "$win" != "$window_now" ]; then
        block[$sess]+="new-window -d -t $target -c $cwd$shell"$'\n'
    else
        # Tiled after each split, so a window takes as many panes as fit at all.
        block[$sess]+="split-window -t $target -c $cwd$shell ; select-layout -t $target tiled"$'\n'
    fi
    session_now=$sess window_now=$win
    tq t "$title"
    block[$sess]+="select-pane -t $pane -T $t"$'\n'
    if [ -n "$resume" ]; then
        tq typed "$cmd"
        block[$sess]+="set-hook -p -t $pane pane-shell-prompt { set-hook -pu pane-shell-prompt ; send-keys -l $typed ; send-keys Enter }"$'\n'
    fi
done
# A grouped session is created right after its original, the only session it needs.
for line in "${grouped[@]}"; do
    IFS=$u read -r _ sess original alternate active <<<"$line"
    tq s "$sess"
    tq o "$original"
    block[$original]+="new-session -d -s $s -t $o"$'\n'
    for w in "${alternate#:}" "${active#:}"; do
        [ -n "$w" ] && tq t "$sess:$w" && block[$original]+="select-window -t $t"$'\n'
    done
done

cmds=$dir/restore/commands.tmux
: >"$cmds"
emit() { printf '%s\n' "$*" >>"$cmds"; }
for want in 0 1 2; do
    for sess in "${sessions[@]}"; do
        rank "$sess"
        [ "$r" = "$want" ] && printf '%s' "${block[$sess]}" >>"$cmds"
    done
done

# Windows: layout, name, then which pane and which windows are active.
alternates=() actives=()
for line in "${windows[@]}"; do
    IFS=$u read -r _ sess win name _ flags layout auto <<<"$line"
    [ "$sess" = 0 ] && continue
    name=${name#:}
    unescape name
    tq target "$sess:$win"
    tq l "$layout"
    tq n "$name"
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
    [ "$sess" = 0 ] || [ "$pact" != 1 ] && continue
    tq pane "$sess:$win.$pidx"
    emit select-pane -t "$pane"
    [[ $wflags == *Z* ]] && emit resize-pane -Z -t "$pane"
done
for target in "${alternates[@]}" "${actives[@]}"; do
    emit select-window -t "$target"
done

"$tmux" source-file "$cmds"
