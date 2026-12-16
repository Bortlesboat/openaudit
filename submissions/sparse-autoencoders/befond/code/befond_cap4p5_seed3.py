"""BeFOND on SynthSAEBench-16k v2, width 4,096.

Decoder-norm cap 4.5, seed 3. The cap was chosen by MCC against the true features of v2, so it
is tuned on the eval; it has no targetL0 and is not ranked.

The SAE code is in befond_core.py, next to this file. load_sae() checks that file's sha256,
then loads this SAE's weights from FOLDER of chanind/befond-synth-sae-bench-16k-v2 at a fixed
commit (befond_core.REVISION) and checks their sha256.
"""

import hashlib
import importlib.util
from pathlib import Path

FOLDER = "cap-4.5/seed-3"
WEIGHTS_SHA256 = "d94c42f049f8adbb282b69f72737340bac8f747f1f1f394a73e98e0339e04f38"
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
