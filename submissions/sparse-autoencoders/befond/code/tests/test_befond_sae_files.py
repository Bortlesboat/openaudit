"""Tests of the BeFOND SAE files: one small file per SAE, all loading befond_core.py.
They need no GPU and no download."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

CODE = Path(__file__).resolve().parents[1]
CORE = CODE / "befond_core.py"
FILES = sorted(p for p in CODE.glob("befond_*.py") if p != CORE)
SUBMISSION = json.loads((CODE.parent / "submission.json").read_text())


def _load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_there_is_one_file_per_sae():
    folders = [_load(p).FOLDER for p in FILES]
    assert len(FILES) == 17 and len(set(folders)) == 17
    assert sum(f.startswith("cap-4/") for f in folders) == 5
    assert sum(f.startswith("cap-4.5/") for f in folders) == 5


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_file_pins_the_core_and_its_weights(path):
    sae_file = _load(path)
    assert sae_file.CORE_SHA256 == hashlib.sha256(CORE.read_bytes()).hexdigest()
    assert len(sae_file.WEIGHTS_SHA256) == 64
    int(sae_file.WEIGHTS_SHA256, 16)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_load_sae_asks_for_its_folder_and_checks_its_weights(path, tmp_path, monkeypatch):
    sae_file = _load(path)
    (tmp_path / sae_file.FOLDER).mkdir(parents=True)
    (tmp_path / sae_file.FOLDER / "model.pt").write_bytes(b"not the weights")
    asked = []
    import huggingface_hub

    def download(repo, name, revision=None):
        asked.append((repo, name, revision))
        return str(tmp_path / name)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    with pytest.raises(ValueError, match=sae_file.WEIGHTS_SHA256):
        sae_file.load_sae("cpu")
    core = _load(CORE)
    assert asked == [(core.REPO, f"{sae_file.FOLDER}/model.pt", core.REVISION)]


def test_a_changed_core_is_refused(monkeypatch):
    sae_file = _load(FILES[0])
    monkeypatch.setattr(sae_file, "CORE_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="befond_core.py sha256"):
        sae_file.load_sae("cpu")


def test_artifacts_match_their_files():
    artifacts = SUBMISSION["artifacts"]
    assert len(artifacts) == 10
    for a in artifacts:
        sae_file = _load(CODE.parent / a["path"])
        cap, seed = sae_file.FOLDER.split("/")
        assert a["params"]["seed"] == seed.removeprefix("seed-")
        assert a["sha256"] == hashlib.sha256((CODE.parent / a["path"]).read_bytes()).hexdigest()
        if cap == "cap-4":  # the paper's setting, at the target L0 its measured L0 lands near
            assert a["params"]["targetL0"] == "25"
        else:  # cap 4.5 was chosen by MCC: shown, not ranked
            assert cap == "cap-4.5" and "targetL0" not in a["params"]
