# Vendored llamascopium

`llamascopium/` is a copy of the `llamascopium` package (formerly `lm-saes`) by the OpenMOSS
Mechanistic Interpretability Team at Fudan University, from
[OpenMOSS/Language-Model-SAEs](https://github.com/OpenMOSS/Language-Model-SAEs) at commit
[`cfd202b18b22007f3a293670b7bbac972bd62093`](https://github.com/OpenMOSS/Language-Model-SAEs/tree/cfd202b18b22007f3a293670b7bbac972bd62093)
(version 2.0.0b34, the revision Neuronpedia pins). All credit for this code goes to its authors.

License: MIT, as declared in the project's `pyproject.toml` (`[project.license] text = "MIT"`). The
repository has no separate LICENSE file at that commit.

We vendor it so that the training runs in `../` can be reproduced without depending on a moving
pre-release. We train per-layer transcoders (its SAE class), cross-layer transcoders (CLT) and Lorsa
with it, and build attribution graphs with `llamascopium.circuits`.

## Changes from upstream

- Removed `analysis/autointerp/` and `runners/autointerp.py` (automated feature interpretation, which
  needs the `openai` and `json-repair` packages), and their imports in `__init__.py`,
  `analysis/__init__.py` and `runners/__init__.py`.
- Added `pyproject.toml` here so that `../setup.sh` can install the package into the venv: the code
  reads its own version from the installed package metadata.

- `circuits/attribution.py`, `greedily_collect_attribution`: faster feature collection. Upstream
  re-ranks the features after every backward batch, re-normalizing the whole attribution matrix and
  appending rows with `torch.cat`. Here rows go into a preallocated buffer and are normalized once,
  the ranking runs every `update_interval` batches (default 4, as circuit-tracer does; 1 ranks like
  upstream), and not at all when every active feature is collected. `attribute()` and
  `LanguageModel.attribute()` take `update_interval`. Tensor parallelism is not supported there.

Nothing else is changed. `database.py` (pymongo) and the `wandb` imports stay because the trainer and
runners import them at module level; `../train.py` uses neither MongoDB nor wandb.
