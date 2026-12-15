"""The items of each eval, for each subject model. A model has one module here (qwen3_8b.py), with
`MODEL`, `REVISION`, `EVALS` (item set -> builder), `build` and `load`."""

from importlib import import_module

MODULES = {"Qwen/Qwen3-8B": "prepare.qwen3_8b"}


def for_model(model: str):
    if model not in MODULES:
        have = ", ".join(MODULES)
        raise SystemExit(f"NLABench has no items for {model} (it has {have})")
    return import_module(MODULES[model])
