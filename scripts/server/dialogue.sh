#!/usr/bin/env bash
# Loopback-only service. A fresh checkout replays until an explicit mode switch.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
name=caac-dialogue
mode_file=.dev/dialogue-model
scope_file=.dev/dialogue-scope
mode=replay
scope=pilot
if [[ -f "$mode_file" ]]; then mode=$(<"$mode_file"); fi
if [[ -f "$scope_file" ]]; then scope=$(<"$scope_file"); fi
case "$mode" in replay|deepseek) ;; *) echo "Invalid dialogue mode" >&2; exit 1 ;; esac
case "$scope" in pilot|development) ;; *) echo "Invalid dialogue scope" >&2; exit 1 ;; esac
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
retrieval=data.get("retrieval",{})
ok = ok and retrieval.get("scope","pilot")==sys.argv[2]
if sys.argv[2]=="development":
    ok = ok and (retrieval.get("keyword_clauses")==data.get("clauses") and
                 retrieval.get("vector_pieces")==data.get("pieces"))
sys.exit(0 if data.get("dialogue_release") and ok else 1)' "$mode" "$scope"
}
start_service() {
    local cmd="$replay_cmd"
    if [[ "$mode" == deepseek ]]; then cmd="$live_cmd"; fi
    cmd="$cmd --scope $scope"
    if ready; then echo "Dialogue ready ($mode, $scope)"; return 0; fi
    if ! tmux has-session -t "=$name" 2>/dev/null; then
      tmux new-session -d -s "$name" -c "$PWD" "export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1; exec $cmd"
    fi
    for _ in {1..90}; do
      if ready; then echo "Dialogue ready ($mode, $scope)"; return 0; fi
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
      case "$cmd" in
        "$replay_cmd "|"$live_cmd "|"$replay_cmd --scope pilot "|"$live_cmd --scope pilot "|\
        "$replay_cmd --scope development "|"$live_cmd --scope development ") ;;
        *) echo "Unexpected service command, refusing to stop." >&2; exit 1 ;;
      esac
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
    if ready; then echo "Dialogue ready ($mode, $scope)"; else echo 'Dialogue offline or in a different mode'; exit 1; fi ;;
  stop) stop_service ;;
  deepseek|replay|pilot|development)
    previous_mode="$mode"
    previous_scope="$scope"
    case "$1" in
      deepseek|replay) mode="$1"; setting="$mode_file" ;;
      pilot|development) scope="$1"; setting="$scope_file" ;;
    esac
    mkdir -p .dev
    if ! ready; then stop_service; fi
    if start_service; then
      printf '%s\n' "$1" > "$setting.tmp"
      mv -f -- "$setting.tmp" "$setting"
    else
      stop_service
      mode="$previous_mode"
      scope="$previous_scope"
      start_service
      exit 1
    fi ;;
  *) echo 'Usage: bash scripts/server/dialogue.sh [start|status|stop|deepseek|replay|pilot|development]' >&2; exit 2 ;;
esac
