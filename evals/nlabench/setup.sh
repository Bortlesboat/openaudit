#!/usr/bin/env bash
# Gets the pinned code of nla-release and of Neuronpedia's NLA verbalizer, applies our patch (for NLAs
# that read more than one vector) and makes the Python environment. Needs git and uv.
set -euo pipefail
cd "$(dirname "$0")"
pin() { python3 -c "import json; print(json.load(open('pins.json'))['$1']['$2'])"; }

clone() { # name dir
  [ -d "$2/.git" ] || git clone --quiet --filter=blob:none --no-checkout "$(pin "$1" repo)" "$2"
}
clone nlaRelease .nla-release
git -C .nla-release checkout --quiet "$(pin nlaRelease commit)"

clone neuronpedia .neuronpedia
git -C .neuronpedia sparse-checkout set apps/nla
patch="$PWD/$(pin neuronpedia patch)"
if ! git -C .neuronpedia apply --reverse --check "$patch" 2>/dev/null; then
  git -C .neuronpedia checkout --quiet "$(pin neuronpedia commit)"
  git -C .neuronpedia apply "$patch"
fi

uv sync --quiet --project .neuronpedia/apps/nla
python=.neuronpedia/apps/nla/.venv/bin/python
uv pip install --quiet --python $python anthropic==0.84.0 datasets==5.2.0 httpx==0.28.1 pandas==3.1.2
uv pip install --quiet --python $python peft==0.22.0 pyarrow==26.0.1 pytest==8.4.2
echo "Ready. Next: ./prepare.sh"
