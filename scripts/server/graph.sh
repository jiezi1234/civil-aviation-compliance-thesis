#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
compose=(sudo -n env "THESIS_UID=$(id -u)" "THESIS_GID=$(id -g)" docker compose --env-file /dev/null -p caac-thesis -f scripts/server/compose.yaml)
case "${1:-status}" in
  start)
    mkdir -p .dev/linux/neo4j/{data,logs}
    .venv/bin/python -I - <<'PY'
from pathlib import Path
import os
from dotenv import dotenv_values
config = dotenv_values(".env", interpolate=False)
password = config.get("NEO4J_PASSWORD") or ""
if (config.get("NEO4J_USERNAME") != "neo4j" or len(password) < 8
        or any(c in password for c in "\n\r") or password.strip() != password):
    raise SystemExit("Check the local Neo4j credentials in .env")
if config.get("NEO4J_URI") != "bolt://127.0.0.1:17687" or config.get("NEO4J_DATABASE") != "neo4j":
    raise SystemExit("Expected the thesis Neo4j endpoint and database")
auth = Path(".dev/linux/neo4j/auth")
value = "neo4j/" + password
if not auth.exists():
    with auth.open("x", encoding="utf-8") as f:
        f.write(value)
if auth.is_symlink() or auth.read_text(encoding="utf-8") != value:
    raise SystemExit("Check the existing database password before changing the auth file")
os.chmod(auth, 0o600)
PY
    "${compose[@]}" up -d --wait --wait-timeout 180 neo4j
    ;;
  status) "${compose[@]}" ps neo4j ;;
  stop) "${compose[@]}" stop neo4j ;;
  *) echo "Usage: bash scripts/server/graph.sh [start|status|stop]" >&2; exit 2 ;;
esac
