"""Checks of the neuron replacement on Gemma 2 2B. Needs a CUDA GPU and the model (skipped otherwise).

  .venv/bin/python -m pytest eval/tests/test_neurons.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if not torch.cuda.is_available():
    pytest.skip("needs a CUDA GPU", allow_module_level=True)

PROMPT = "The capital of the state containing Dallas is"
LAYERS = [0, 12, 25]


@pytest.fixture(scope="module")
def model():
    from llamascopium import LanguageModelConfig, load_model

    m = load_model(
        LanguageModelConfig(
            model_name="google/gemma-2-2b", device="cuda", dtype=torch.float32, backend="transformer_lens"
        )
    )
    m.eval()
    for p in m.parameters():
        p.requires_grad_(False)
    return m


@pytest.fixture(scope="module")
def cache(model):
    hooks = [f"blocks.{l}.{h}" for l in LAYERS for h in ("ln2.hook_normalized", "hook_mlp_out")]
    _, c = model.run_with_cache(PROMPT, names_filter=hooks)
    return c


@pytest.mark.parametrize("layer", LAYERS)
def test_all_neurons_reconstruct_the_mlp_exactly(model, cache, layer):
    from neurons import NeuronReplacement

    rm = NeuronReplacement(model, layer, top_k=model.cfg.d_mlp)
    x = cache[f"blocks.{layer}.ln2.hook_normalized"]
    target = cache[f"blocks.{layer}.hook_mlp_out"]
    recon = rm.decode(rm.encode(x))
    assert torch.allclose(recon, target, rtol=1e-3, atol=1e-3 * target.abs().max().item())


@pytest.mark.parametrize("layer", LAYERS)
def test_topk_keeps_k_neurons_per_token(model, cache, layer):
    from neurons import NeuronReplacement

    rm = NeuronReplacement(model, layer, top_k=64)
    acts = rm.encode(cache[f"blocks.{layer}.ln2.hook_normalized"])
    assert acts.shape[-1] == 2 * model.cfg.d_mlp
    assert ((acts != 0).sum(-1) <= 64).all()
    assert (acts >= 0).all()


@pytest.mark.parametrize("grad_mode", ["half", "up"])
def test_edges_into_a_neuron_add_up_to_its_activation(model, cache, grad_mode):
    """Activation = sum over inputs of gradient x input, so a feature's incoming edges add up to it."""
    from neurons import NeuronReplacement

    layer = 12
    rm = NeuronReplacement(model, layer, top_k=64, grad_mode=grad_mode)
    x = cache[f"blocks.{layer}.ln2.hook_normalized"][0, -1:].clone().requires_grad_(True)
    acts = rm.encode(x)
    for i in acts[0].nonzero().flatten()[:8].tolist():
        (grad,) = torch.autograd.grad(acts[0, i], x, retain_graph=True)
        assert (grad * x).sum().item() == pytest.approx(acts[0, i].item(), rel=1e-3)
