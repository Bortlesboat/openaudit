"""Replacement layers that are not in llamascopium as-is, kept outside vendor/.

- SkipTranscoder: a per-layer transcoder plus a dense linear skip connection, out = decode(f) + x W_skip
  (as in "Transcoders Beat Sparse Autoencoders for Interpretability", Paulo et al. 2025). The skip
  path is linear, so attribution passes through it exactly, like a frozen attention pattern.
- lorsa_config: llamascopium's Lorsa (low-rank sparse attention) set up for a TransformerLens model.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

import torch
from torch import nn

from llamascopium.models.sae import SAEConfig, SparseAutoEncoder


# SKIP_AS_ERROR=1 (scoring only): leave every linear skip path (this transcoder's W_skip and the neuron
# correction's W_skip) out of the reconstruction, so the error node carries it. A skip path is a dense
# linear map with no features; left in, its edges count as explained and lift the replacement score.
SKIP_AS_ERROR = os.environ.get("SKIP_AS_ERROR", "0") == "1"


class SkipTranscoder(SparseAutoEncoder):
    def __init__(self, cfg: SAEConfig, device_mesh=None):
        super().__init__(cfg, device_mesh=device_mesh)
        self.W_skip = nn.Parameter(torch.zeros(cfg.d_model, cfg.d_model, device=cfg.device, dtype=cfg.dtype))
        self._skip_x: torch.Tensor | None = None

    # encode() keeps its input for decode(): llamascopium's attribution calls encode at the input hook
    # and decode at the output hook, with nothing else passed between them.
    def encode(self, x, *args, **kwargs):  # type: ignore[override]
        self._skip_x = x
        return super().encode(x, *args, **kwargs)

    def decode(self, feature_acts, **kwargs):  # type: ignore[override]
        out = super().decode(feature_acts, **kwargs)
        assert self._skip_x is not None, "SkipTranscoder.decode needs encode() first"
        if SKIP_AS_ERROR:  # the linear skip path is left to the error node: not counted as explained
            return out
        x = self._skip_x
        return out + (x.to(self.W_skip.dtype) @ self.W_skip).to(out.dtype)

    @torch.no_grad()
    def standardize_parameters_of_dataset_norm(self):
        assert self.dataset_average_activation_norm is not None
        d = self.cfg.d_model
        in_f = math.sqrt(d) / self.dataset_average_activation_norm[self.cfg.hook_point_in]
        out_f = math.sqrt(d) / self.dataset_average_activation_norm[self.cfg.hook_point_out]
        self.W_skip.mul_(in_f / out_f)
        super().standardize_parameters_of_dataset_norm()

    @classmethod
    def load(cls, path: str | Path, device: str = "cuda", dtype: torch.dtype = torch.float32) -> "SkipTranscoder":
        from safetensors.torch import load_file

        path = Path(path)
        raw = json.loads((path / "config.json").read_text())
        raw.update(device=device, dtype=dtype)
        cfg = SAEConfig.model_validate({k: v for k, v in raw.items() if k in SAEConfig.model_fields})
        m = cls(cfg)
        state = load_file(str(path / "sae_weights.safetensors"), device=device)
        m.load_state_dict({k: v.to(dtype) for k, v in state.items()}, strict=False)
        missing = {n for n, _ in m.named_parameters()} - set(state)
        assert not missing, f"missing weights: {missing}"
        return m


def lorsa_config(model: Any, layer: int, cfg: dict[str, Any]):
    """LorsaConfig for one attention layer of a TransformerLens model.

    The query/key heads copy the model's own attention at init (n_qk_heads must be a multiple of the
    model's head count; each head's keys are shared by n_qk_heads / n_heads Lorsa heads). Rotary
    settings come from the model. Gemma 2 specifics:
      - query_pre_attn_scalar is 256 = d_head for 2B, so the default 1/sqrt(d_head) scale matches.
      - Attention logit softcapping (tanh at 50) is not in Lorsa: Lorsa learns its own patterns.
      - Sliding-window layers use a 4096-token window, longer than our 1024-token contexts, so every
        layer is plain causal attention here.
      - Grouped-query attention: TransformerLens expands keys to every query head, and Lorsa's init
        copies from that.
    """
    import torch as _torch

    from llamascopium.models.lorsa import LorsaConfig

    mc = model.cfg
    lc = cfg.get("lorsa", {})
    scale = math.sqrt(mc.query_pre_attn_scalar) if getattr(mc, "query_pre_attn_scalar", None) else None
    return LorsaConfig(
        hook_point_in=cfg["hook_in"].format(layer=layer),
        hook_point_out=cfg["hook_out"].format(layer=layer),
        d_model=cfg["d_model"],
        expansion_factor=cfg["d_sae"] / cfg["d_model"],
        n_qk_heads=int(lc.get("n_qk_heads", 8 * mc.n_heads)),
        d_qk_head=mc.d_head,
        positional_embedding_type="rotary",
        rotary_dim=mc.rotary_dim,
        rotary_base=int(mc.rotary_base),
        rotary_adjacent_pairs=mc.rotary_adjacent_pairs,
        n_ctx=cfg["context_size"],
        attn_scale=scale,
        act_fn=cfg["act_fn"],
        top_k=int(cfg["top_k"]),
        norm_activation="dataset-wise",
        dtype=_torch.float32,
        device="cuda",
    )
