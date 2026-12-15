#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
uv="$PWD/.dev/linux/bin/uv"
mkdir -p .dev/linux
if [ ! -x "$uv" ]; then uv=$(command -v uv); fi
export UV_CACHE_DIR="$PWD/.dev/linux/cache" UV_INDEX_URL="${UV_INDEX_URL:-https://mirrors.tencentyun.com/pypi/simple}" UV_PYTHON_DOWNLOADS=never UV_HTTP_TIMEOUT=50
python=$("$uv" python find --managed-python 3.12.12)
if [ -f .venv/Scripts/python.exe ] && [ ! -e .venv/bin/python ]; then
    test ! -e .dev/windows-venv
    mv -T --no-clobber -- .venv .dev/windows-venv
    test ! -e .venv
fi
if [ ! -e .venv ]; then "$uv" venv --python "$python" .venv; fi
if [ ! -e .venv/bin/uv ] && [ ! -L .venv/bin/uv ]; then ln -s "$uv" .venv/bin/uv; fi
.venv/bin/python -I -c 'import sys; assert sys.version_info[:3]==(3,12,12)'
"$uv" export --offline --frozen --no-header --no-emit-project -o .dev/linux/requirements-core.txt >/dev/null
"$uv" pip install --python .venv/bin/python --only-binary :all: --require-hashes --no-deps -r .dev/linux/requirements-core.txt >.dev/linux/install-locked.log 2>&1 || { tail -15 .dev/linux/install-locked.log; exit 1; }
"$uv" pip install --python .venv/bin/python --only-binary :all: -r scripts/requirements-caac.txt >.dev/linux/install-corpus.log 2>&1 || { tail -15 .dev/linux/install-corpus.log; exit 1; }
"$uv" pip check --python .venv/bin/python
"$uv" pip freeze --python .venv/bin/python > .dev/linux/installed.txt
mkdir -p data/chroma .dev/linux/neo4j/data .dev/linux/neo4j/logs .dev/linux/checks
.venv/bin/python -V
