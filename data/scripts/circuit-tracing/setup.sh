#!/usr/bin/env bash
# Makes the venv for train.py in .venv (about 8 GB, most of it torch). Run it once. VENV sets a
# different folder. Needs uv (https://docs.astral.sh/uv/).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
VENV=${VENV:-$HERE/.venv}
INDEX=(--index-url https://pypi.org/simple --extra-index-url https://download.pytorch.org/whl/cu128 --index-strategy unsafe-best-match)

[ -x "$VENV/bin/python" ] || uv venv -q -p 3.12 "$VENV"
uv pip sync -q --python "$VENV/bin/python" "${INDEX[@]}" "$HERE/requirements.txt"
uv pip install -q --python "$VENV/bin/python" --no-deps -e "$HERE/vendor"
"$VENV/bin/python" "$HERE/train.py" --check
