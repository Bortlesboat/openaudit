"""Tests of befond_core.py, the shared code of the BeFOND SAE files. No GPU and no download."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import sys
from pathlib import Path

import pytest
import torch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]  # the repository root


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


befond = _load("befond_core", HERE.parent / "befond_core.py")


def _model(d=12, k=40, seed=0, shared_variance=True):
    g = torch.Generator().manual_seed(seed)
    decoder = torch.randn(d, k, generator=g) * 0.6
    prior = torch.full((k,), -3.0) + 0.5 * torch.randn(k, generator=g)
    log_variance = (torch.zeros(1) if shared_variance else 0.3 * torch.randn(d, generator=g))
    bias = 0.1 * torch.randn(d, generator=g)
    return decoder, prior, log_variance, bias


def _inputs(decoder, bias, n=64, seed=1):
    g = torch.Generator().manual_seed(seed)
    z = (torch.rand(n, decoder.shape[1], generator=g) < 0.1).float()
    return z @ decoder.T + bias + 0.05 * torch.randn(n, decoder.shape[0], generator=g)


def _reference_probabilities(x, decoder, prior, log_variance, bias, steps, beta=1.0):
    """BeFOND's ETD1 update with h = inf and prior retention 1, written out in float64:
    u <- u + (1/beta) * (Phi^T L (x - b - Phi p) - 0.5 * g * (1 - 2p)), g_k = sum_d L_d Phi_dk^2."""
    phi, x = decoder.double(), x.double()
    precision = torch.exp(-log_variance.double()).expand(phi.shape[0])
    g = (precision[:, None] * phi.square()).sum(0)
    u = prior.double().expand(len(x), -1).clone()
    for _ in range(steps):
        p = torch.sigmoid(u)
        residual = x - bias.double() - p @ phi.T
        u = u + ((residual * precision) @ phi - 0.5 * g * (1 - 2 * p)) / beta
    return torch.sigmoid(u)


@pytest.mark.parametrize("shared_variance", [True, False])
def test_encode_matches_the_update_rule(shared_variance):
    decoder, prior, log_variance, bias = _model(shared_variance=shared_variance)
    x = _inputs(decoder, bias)
    sae = befond.BeFONDSAE(decoder, prior, log_variance, bias, steps=30)
    p = _reference_probabilities(x, decoder, prior, log_variance, bias, steps=30)
    expected = (p * (p > 0.5) * decoder.double().norm(dim=0)).float()
    codes = sae.encode(x)
    assert torch.equal(codes != 0, expected != 0)
    torch.testing.assert_close(codes, expected, rtol=1e-4, atol=1e-5)


def test_decode_is_the_thresholded_posterior_mean_reconstruction():
    decoder, prior, log_variance, bias = _model()
    x = _inputs(decoder, bias)
    sae = befond.BeFONDSAE(decoder, prior, log_variance, bias, steps=20)
    p = _reference_probabilities(x, decoder, prior, log_variance, bias, steps=20).float()
    torch.testing.assert_close(sae(x), (p * (p > 0.5)) @ decoder.T + bias, rtol=1e-4, atol=1e-5)
    torch.testing.assert_close(sae.decode(torch.zeros(3, decoder.shape[1])), bias.expand(3, -1))


def test_sae_interface_and_unit_decoder_rows():
    decoder, prior, log_variance, bias = _model()
    sae = befond.BeFONDSAE(decoder, prior, log_variance, bias)
    assert sae.W_dec.shape == (decoder.shape[1], decoder.shape[0])
    torch.testing.assert_close(sae.W_dec.norm(dim=1), torch.ones(decoder.shape[1]))
    assert sae.device == torch.device("cpu") and sae.dtype == torch.float32
    assert sae.steps == befond.STEPS == 100
    x = _inputs(decoder, bias).reshape(4, 16, -1)  # leading dimensions are kept
    assert sae.encode(x).shape == (4, 16, decoder.shape[1])
    assert (sae.encode(x) >= 0).all()


def test_passes_the_harness_check():
    sys.path.insert(0, str(ROOT / "evals" / "sparse-autoencoders"))
    common = _load("harness_common", ROOT / "evals" / "sparse-autoencoders" / "common.py")
    decoder, prior, log_variance, bias = _model(d=768, k=64)
    common.check_sae(befond.BeFONDSAE(decoder, prior, log_variance, bias), 768, "cpu")


def test_encode_restores_tf32_flags():
    decoder, prior, log_variance, bias = _model()
    sae = befond.BeFONDSAE(decoder, prior, log_variance, bias, steps=2)
    before = torch.backends.cuda.matmul.allow_tf32, torch.backends.cudnn.allow_tf32
    sae.encode(_inputs(decoder, bias))
    assert (torch.backends.cuda.matmul.allow_tf32, torch.backends.cudnn.allow_tf32) == before


def test_from_bundle_reads_settings_and_rejects_other_integrators():
    decoder, prior, log_variance, bias = _model()
    state = {"decoder": decoder, "prior_logits": prior, "log_variance": log_variance, "bias": bias}
    config = {"model": {"inference_integrator": "etd1", "inference_h": "inf", "t_inner": 1,
                        "inference_prior_mix": "logit", "inference_prior_retention": 1.0}}
    sae = befond.from_bundle(state, config)
    assert math.isclose(sae.gain, 1 / befond.BETA) and not sae.training
    tuned = befond.from_bundle(state, {**config, "train": {"kl_beta": 1.15}})
    assert tuned.beta == 1.15 and math.isclose(tuned.gain, 1 / 1.15)
    with pytest.raises(ValueError):
        befond.from_bundle(state, {"model": {**config["model"], "inference_integrator": "euler"}})


def _fake_hub(tmp_path, monkeypatch, folder, kl_beta=None):
    """A Hugging Face folder in tmp_path, served by a fake hf_hub_download. Returns the sha256."""
    decoder, prior, log_variance, bias = _model()
    (tmp_path / folder).mkdir(parents=True)
    torch.save({"decoder": decoder, "prior_logits": prior, "log_variance": log_variance, "bias": bias},
               tmp_path / folder / "model.pt")
    train = {} if kl_beta is None else {"kl_beta": kl_beta}
    (tmp_path / folder / "metadata.json").write_text(json.dumps(
        {"config": {"model": {"inference_integrator": "etd1"}, "train": train}}))
    import huggingface_hub

    def download(repo, name, revision=None):
        assert repo == befond.REPO and revision == befond.REVISION
        return str(tmp_path / name)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    return hashlib.sha256((tmp_path / folder / "model.pt").read_bytes()).hexdigest()


def test_load_checks_the_weights_hash(tmp_path, monkeypatch):
    digest = _fake_hub(tmp_path, monkeypatch, "cap-4/seed-0")
    sae = befond.load("cap-4/seed-0", digest, "cpu")
    assert sae.W_dec.shape == (40, 12) and sae.beta == befond.BETA
    with pytest.raises(ValueError, match="cap-4/seed-0/model.pt sha256"):
        befond.load("cap-4/seed-0", "0" * 64, "cpu")


def test_load_takes_beta_from_the_training_config(tmp_path, monkeypatch):
    digest = _fake_hub(tmp_path, monkeypatch, "sweep/cap-4-beta-1.15", kl_beta=1.15)
    sae = befond.load("sweep/cap-4-beta-1.15", digest, "cpu")
    assert sae.beta == 1.15 and math.isclose(sae.gain, 1 / 1.15)
