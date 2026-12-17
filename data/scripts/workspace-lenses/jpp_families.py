"""Register Gemma 2, Gemma 3 and Llama with the J++ recipe's RelP rules.

Temporary: delete this file (and its hook in jpp_cli_gpu.py) once the pinned jpp_lens commit
includes https://github.com/safety-research/jpp_lens/pull/2, which adds these classes upstream.

safety-research/jpp_lens patches only the RMSNorm and gated-MLP classes it lists, and raises on any
other, so a fit on Gemma 2, Gemma 3 or Llama stops at the first unknown class. Their classes have the
same forwards as classes it already covers:

- ``Gemma2RMSNorm`` / ``Gemma3RMSNorm``: ``(x_f * rsqrt(mean(x_f^2) + eps)) * (1 + w_f)``, then
  ``type_as(x)`` -- the Qwen3.5 forward.
- ``LlamaRMSNorm``: ``w * (x_f * rsqrt(...)).to(dtype)`` with ``variance_epsilon`` -- the Qwen2 forward.
- ``Gemma2MLP`` / ``Gemma3MLP`` / ``LlamaMLP``: ``down(act(gate(x)) * up(x))``, GELU-tanh or SiLU.

The recipe's identity rule rewrites the activation as ``z * gate(z).detach()``, which is equal to the
stock kernel only up to rounding. For these families the activation is replaced instead by an
autograd function that runs the stock kernel forward and returns ``grad * gate(z)`` backward: the same
gradient, and a forward that is bit-exact. Only a fit on one of these families registers them, so a
Qwen, OLMo or Gemma 4 fit runs exactly as the recipe ships it.

The same registration bubskee used for the Gemma 3 12B and Llama 3.1 8B Instruct J++ Lenses
(bubskee/gemma-3-12b-pt-r-jpp-lenses, training/runtime.py). ``register()`` is called before the
recipe's CLI runs. ``python jpp_families.py`` checks, on tiny random models of each family, that the
patched forward is bit-exact with the stock one and that every norm and MLP outside attention is
patched, so a transformers change that breaks the equivalence fails before a GPU hour is spent.
"""

import math
import sys

import torch

#: The ``model_type`` values (config.json, or its text_config) that need ``register()``.
FAMILIES = {"gemma2", "gemma3", "gemma3_text", "llama"}

EXTRA_RMSNORMS = {
    "Gemma2RMSNorm": "_qwen3_5_rmsnorm_lrp_forward",
    "Gemma3RMSNorm": "_qwen3_5_rmsnorm_lrp_forward",
    "LlamaRMSNorm": "_qwen2_rmsnorm_lrp_forward",
}
EXTRA_GATED_MLPS = ("Gemma2MLP", "Gemma3MLP", "LlamaMLP")


class _ExactGeluTanh(torch.autograd.Function):
    """``F.gelu(z, approximate="tanh")`` forward; the identity rule's ``grad * gate(z)`` backward."""

    @staticmethod
    def forward(ctx, z):
        ctx.save_for_backward(z)
        return torch.nn.functional.gelu(z, approximate="tanh")

    @staticmethod
    def backward(ctx, grad):
        (z,) = ctx.saved_tensors
        zf = z.float()
        gate = 0.5 * (
            1.0 + torch.tanh(math.sqrt(2.0 / math.pi) * (zf + 0.044715 * zf.pow(3)))
        )
        return grad * gate.to(z.dtype)


class _ExactSilu(torch.autograd.Function):
    """``F.silu(z)`` forward; the identity rule's ``grad * sigmoid(z)`` backward."""

    @staticmethod
    def forward(ctx, z):
        ctx.save_for_backward(z)
        return torch.nn.functional.silu(z)

    @staticmethod
    def backward(ctx, grad):
        (z,) = ctx.saved_tensors
        return grad * z.sigmoid()


def model_type(hf_model_name: str) -> str:
    """The text decoder's ``model_type`` from the checkpoint's config.json."""
    import json

    from huggingface_hub import hf_hub_download

    with open(hf_hub_download(hf_model_name, "config.json")) as f:
        cfg = json.load(f)
    return str(
        (cfg.get("text_config") or cfg).get("model_type") or cfg.get("model_type")
    )


def register() -> None:
    """Add the extra families to the recipe's RelP tables, in place."""
    import workspace_lens.lrp.lrp as rules

    for cls, forward in EXTRA_RMSNORMS.items():
        rules._RMSNORM_LRP_FORWARDS.setdefault(cls, getattr(rules, forward))
    rules._KNOWN_GATED_MLPS = tuple(
        dict.fromkeys(rules._KNOWN_GATED_MLPS + EXTRA_GATED_MLPS)
    )
    rules._IDENTITY_RULE_ACTIVATIONS["GELUTanh"] = _ExactGeluTanh.apply
    rules._IDENTITY_RULE_ACTIVATIONS["SiLU"] = _ExactSilu.apply
    rules._IDENTITY_RULE_ACTIVATIONS["SiLUActivation"] = _ExactSilu.apply


def _tiny(family: str):
    """A random 3-layer model of ``family``, in fp32 and bf16."""
    from transformers import (
        AutoModelForCausalLM,
        Gemma2Config,
        Gemma3TextConfig,
        LlamaConfig,
    )

    common = {
        "vocab_size": 128,
        "hidden_size": 64,
        "intermediate_size": 128,
        "num_hidden_layers": 3,
        "num_attention_heads": 4,
        "num_key_value_heads": 2,
        "head_dim": 16,
        "max_position_embeddings": 64,
    }
    if family == "gemma2":
        config = Gemma2Config(**common, hidden_activation="gelu_pytorch_tanh")
    elif family == "gemma3":
        config = Gemma3TextConfig(
            **common, hidden_activation="gelu_pytorch_tanh", sliding_window=8
        )
    else:
        config = LlamaConfig(**common)
    config._attn_implementation = "eager"
    torch.manual_seed(0)
    model = AutoModelForCausalLM.from_config(config)
    # Norm weights start at 0 or 1; move them so the (1 + w) and w placements differ.
    with torch.no_grad():
        for name, p in model.named_parameters():
            if "norm" in name:
                p.add_(torch.randn_like(p) * 0.1)
    return model.eval()


def selftest() -> None:
    """Bit-exact forward and full patch coverage on each family; raise on any miss."""
    import workspace_lens.lrp.lrp as rules

    register()
    for family in ("gemma2", "gemma3", "llama"):
        for dtype in (torch.float32, torch.bfloat16):
            model = _tiny(family).to(dtype)
            ids = torch.randint(0, 128, (2, 12))
            with torch.no_grad():
                stock = model(ids, use_cache=False).logits
                with rules.apply_lrp_rules_for_mode(model.model, "rlens") as report:
                    patched = model(ids, use_cache=False).logits
            assert torch.equal(stock, patched), (
                f"{family} {dtype}: the RelP rules changed the forward"
            )
            n = model.config.num_hidden_layers
            per_layer = 4 if family.startswith("gemma") else 2
            assert len(report.mlp_rule) == n, (family, report.mlp_rule)
            assert len(report.ln_rule) == per_layer * n + 1, (family, report.ln_rule)
            assert not any("self_attn" in name for name in report.ln_rule), (
                report.ln_rule
            )
            # The rules must change the backward, or the fit is a plain Jacobian lens.
            x = model.model.embed_tokens(ids).detach().requires_grad_(True)
            model.model(inputs_embeds=x).last_hidden_state.sum().backward()
            plain = x.grad.clone()
            x.grad = None
            with rules.apply_lrp_rules_for_mode(model.model, "rlens"):
                model.model(inputs_embeds=x).last_hidden_state.sum().backward()
            assert not torch.equal(plain, x.grad), (
                f"{family} {dtype}: the RelP rules left the backward alone"
            )
            print(
                f"ok {family} {dtype}: {len(report.ln_rule)} norms, {len(report.mlp_rule)} MLPs, forward bit-exact"
            )


if __name__ == "__main__":
    selftest()
    sys.exit(0)
