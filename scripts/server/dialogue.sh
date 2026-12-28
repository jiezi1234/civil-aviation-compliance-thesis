#!/usr/bin/env bash
# Run the loopback-only replay service in the project's tmux session.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
name=caac-dialogue
ready() {
  curl -fsS --noproxy '*' --max-time 2 http://127.0.0.1:18781/health 2>/dev/null |
    .venv/bin/python -I -c 'import sys,json
try:
    data=json.load(sys.stdin)
except ValueError:
    sys.exit(1)
sys.exit(0 if data.get("dialogue_release") and data.get("live_models") is False else 1)'
}
case "${1:-status}" in
  start)
    if ready; then echo 'Dialogue already running'; exit 0; fi
    if ! tmux has-session -t "=$name" 2>/dev/null; then
      tmux new-session -d -s "$name" -c "$PWD" 'exec .venv/bin/python -B -u scripts/caac_ask.py serve'
    fi
    for _ in {1..40}; do
      if ready; then echo 'Dialogue ready'; exit 0; fi
      tmux has-session -t "=$name" 2>/dev/null || break
      sleep 1
    done
    echo 'Could not start the local dialogue API. Check the project environment and port 18781.' >&2
    exit 1 ;;
  status)
    if ready; then echo 'Dialogue ready'; else echo 'Dialogue offline or in a different mode'; exit 1; fi ;;
  stop)
    if tmux has-session -t "=$name" 2>/dev/null; then
      pid="$(tmux display-message -p -t "=$name:" '#{pane_pid}')"
      test "$(readlink "/proc/$pid/cwd")" = "$PWD"
      test "$(tr '\0' ' ' < "/proc/$pid/cmdline")" = '.venv/bin/python -B -u scripts/caac_ask.py serve '
      kill -TERM "$pid"
      for _ in {1..20}; do
        if ! tmux has-session -t "=$name" 2>/dev/null; then exit 0; fi
        sleep 0.25
      done
      exit 1
    fi ;;
  *) echo 'Usage: bash scripts/server/dialogue.sh [start|status|stop]' >&2; exit 2 ;;
esac
