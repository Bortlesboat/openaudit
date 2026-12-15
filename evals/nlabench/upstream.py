"""Reads the prompts and the scoring code of nla-release from its pinned checkout.

Most of its judge scripts run when they are imported, so `constants` reads their string and number
constants from the source with `ast` and does not run them. `module` imports the files that only
define functions.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import sys
from functools import cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "pins.json").read_text())
ROOT = Path(os.environ.get("NLA_RELEASE_DIR") or HERE / ".nla-release")


@cache
def constants(path: str) -> dict:
    """The module-level names of `path` (under nla-release) that are literals."""
    out = {}
    for node in ast.parse((ROOT / path).read_text()).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                try:
                    out[target.id] = ast.literal_eval(node.value)
                except ValueError:
                    pass
    return out


@cache
def module(path: str):
    """Imports a file of nla-release that has no import side effects."""
    file = ROOT / path
    name = f"nla_release_{file.stem}"
    if str(file.parent) not in sys.path:
        sys.path.insert(0, str(file.parent))
    spec = importlib.util.spec_from_file_location(name, file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod
