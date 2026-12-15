#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
export ANONYMIZED_TELEMETRY=False HF_HUB_DISABLE_TELEMETRY=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
unset PYTHONOPTIMIZE
mkdir -p .dev/linux/checks
.venv/bin/uv pip check --python .venv/bin/python
.venv/bin/python -B -u scripts/check_dev.py --pdf .dev/samples/fod-02.pdf
.venv/bin/python -B scripts/check_q04.py --output .dev/linux/checks/q04.json
.venv/bin/python -B scripts/server/check_corpus.py
