#!/usr/bin/env bash
# Runs run.py in the environment of setup.sh, after it checks that the pinned code is in place.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
pin() { python3 -c "import json; print(json.load(open('$here/pins.json'))['$1']['$2'])"; }
check() { # name dir
  if [ "$(git -C "$here/$2" rev-parse HEAD 2>/dev/null)" != "$(pin "$1" commit)" ]; then
    echo "$2 is not at the pinned commit: run ./setup.sh" >&2
    exit 1
  fi
}
check nlaRelease .nla-release
check neuronpedia .neuronpedia
git -C "$here/.neuronpedia" apply --reverse --check "$here/$(pin neuronpedia patch)" || {
  echo "The patch is not applied to .neuronpedia: run ./setup.sh" >&2
  exit 1
}
export PYTHONPATH="$here"
export PATH="$here/.neuronpedia/apps/nla/.venv/bin:$PATH" # vLLM starts ninja from it
exec python "$here/run.py" "$@"
