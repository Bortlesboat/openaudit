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

Nothing else is changed. `database.py` (pymongo) and the `wandb` imports stay because the trainer and
runners import them at module level; `../train.py` uses neither MongoDB nor wandb.
