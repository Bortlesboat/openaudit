"""BeFOND on SynthSAEBench-16k v2, width 4,096.

A run of the cap sweep, reported in the README: decoder-norm cap 4.5 with beta 1.15, seed 0.
Not an artifact.

The SAE code is in befond_core.py, next to this file. load_sae() checks that file's sha256,
then loads this SAE's weights from FOLDER of chanind/befond-synth-sae-bench-16k-v2 at a fixed
commit (befond_core.REVISION) and checks their sha256.
"""

import hashlib
import importlib.util
from pathlib import Path

FOLDER = "sweep/cap-4.5-beta-1.15"
WEIGHTS_SHA256 = "a81461750fbe3832a0e557afb713e0fc4edd0152bf5c2ea8cf4377d5c51349b2"
CORE_SHA256 = "9b9612eab5e1b335bbc845ae1b96371b932a0198822194b8774f8745bd590542"


def _core():
    path = Path(__file__).with_name("befond_core.py")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != CORE_SHA256:
        raise ValueError(f"befond_core.py sha256 {digest} != {CORE_SHA256}")
    spec = importlib.util.spec_from_file_location("befond_core", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_sae(device: str):
    return _core().load(FOLDER, WEIGHTS_SHA256, device)
