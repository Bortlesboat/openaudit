"""BeFOND on SynthSAEBench-16k v2, width 4,096.

Decoder-norm cap 4 (the paper's setting), seed 4: targetL0 25 (its L0 is 25.6 on our own
samples).

The SAE code is in befond_core.py, next to this file. load_sae() checks that file's sha256,
then loads this SAE's weights from FOLDER of chanind/befond-synth-sae-bench-16k-v2 at a fixed
commit (befond_core.REVISION) and checks their sha256.
"""

import hashlib
import importlib.util
from pathlib import Path

FOLDER = "cap-4/seed-4"
WEIGHTS_SHA256 = "0400d7d73961422a21af0b056ebdb5111425ecf4b090e44f750cac671704cba6"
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
