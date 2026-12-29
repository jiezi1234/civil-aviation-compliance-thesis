#!/usr/bin/env bash
# Loopback-only service. A fresh checkout replays until an explicit mode switch.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
name=caac-dialogue
mode_file=.dev/dialogue-model
mode=replay
if [[ -f "$mode_file" ]]; then mode=$(<"$mode_file"); fi
case "$mode" in replay|deepseek) ;; *) echo "Invalid dialogue mode" >&2; exit 1 ;; esac
replay_cmd='.venv/bin/python -B -u scripts/caac_ask.py serve'
live_cmd="$replay_cmd --live --provider deepseek"
ready() {
  curl -fsS --noproxy '*' --max-time 2 http://127.0.0.1:18781/health 2>/dev/null |
    .venv/bin/python -I -c 'import sys,json
try:
    data=json.load(sys.stdin)
except ValueError:
    sys.exit(1)
ok = (data.get("live_models") is False if sys.argv[1]=="replay" else
      data.get("live_models") is True and data.get("chat_model")=="deepseek-flash")
sys.exit(0 if data.get("dialogue_release") and ok else 1)' "$mode"
}
start_service() {
    local cmd="$replay_cmd"
    if [[ "$mode" == deepseek ]]; then cmd="$live_cmd"; fi
    if ready; then echo "Dialogue ready ($mode)"; return 0; fi
    if ! tmux has-session -t "=$name" 2>/dev/null; then
      tmux new-session -d -s "$name" -c "$PWD" "exec $cmd"
    fi
    for _ in {1..40}; do
      if ready; then echo "Dialogue ready ($mode)"; return 0; fi
      tmux has-session -t "=$name" 2>/dev/null || break
      sleep 1
    done
    echo 'Could not start the local dialogue API. Check the project environment and port 18781.' >&2
    return 1
}
stop_service() {
    local pid cmd
    if tmux has-session -t "=$name" 2>/dev/null; then
      pid="$(tmux display-message -p -t "=$name:" '#{pane_pid}')"
      test "$(readlink "/proc/$pid/cwd")" = "$PWD"
      cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline")"
      [[ "$cmd" == "$replay_cmd " || "$cmd" == "$live_cmd " ]]
      kill -TERM "$pid"
      for _ in {1..20}; do
        if ! tmux has-session -t "=$name" 2>/dev/null; then return 0; fi
        sleep 0.25
      done
      exit 1
    fi
}
case "${1:-status}" in
  start) start_service ;;
  status)
    if ready; then echo "Dialogue ready ($mode)"; else echo 'Dialogue offline or in a different mode'; exit 1; fi ;;
  stop) stop_service ;;
  deepseek|replay)
    previous="$mode"
    mode="$1"
    mkdir -p .dev
    if ! ready; then stop_service; fi
    if start_service; then
      printf '%s\n' "$mode" > "$mode_file.tmp"
      mv -f -- "$mode_file.tmp" "$mode_file"
    else
      stop_service
      mode="$previous"
      start_service
      exit 1
    fi ;;
  *) echo 'Usage: bash scripts/server/dialogue.sh [start|status|stop|deepseek|replay]' >&2; exit 2 ;;
esac
