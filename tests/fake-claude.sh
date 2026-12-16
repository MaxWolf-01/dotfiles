#!/usr/bin/env bash
# A stand-in for an interactive Claude Code session, run as a tmux pane's command: it draws Claude Code's input box,
# a rule above and under its `❯` line, empty but for a placeholder in dim text as Claude Code draws one, and appends each message sent from it to $1, a line each. Its entry in the
# session registry is the test's to write, which `registry` below does.
#   registry <home> <pane> <session> <status>: register the session the pane runs, as Claude Code would
if [ "${1:-}" = registry ]; then
    home=$2 pane=$3 session=$4 status=$5
    pid=$(tmux display-message -p -t "$pane" '#{pane_pid}')
    mkdir -p "$home/.claude/sessions"
    printf '{"pid":%s,"sessionId":"%s","tmux":"t:@0.%s","status":"%s","entrypoint":"cli","kind":"interactive"}\n' \
        "$pid" "$session" "$pane" "$status" > "$home/.claude/sessions/$pid.json.new"
    mv "$home/.claude/sessions/$pid.json.new" "$home/.claude/sessions/$pid.json"
    exit
fi
rule=$(printf '─%.0s' $(seq 30))
while :; do
    printf '\033[2J\033[H%s\n❯ \033[2mTry "a placeholder"\033[0m\n%s\033[1A\033[3G' "$rule" "$rule"
    IFS= read -r line || exit
    printf '%s\n' "$line" >> "$1"
done
