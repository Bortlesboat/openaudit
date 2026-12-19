"""A replacement for attention with no features: its error node is the whole attention output.

Attribution freezes attention patterns, which makes attention an exact linear map with no error
node: an MLP-only replacement pays nothing for attention. Splicing this module in at every layer's
attention (blocks.L.ln1.hook_normalized -> blocks.L.hook_attn_out) turns all of attention into error,
so an MLP-only replacement is scored as if its attention replacement explained nothing, the fair
counterpart of a graph with Lorsa (whose unexplained attention output is error too).
"""

from __future__ import annotations

from typing import Any

import torch

from llamascopium.models.sae import SAEConfig, SparseAutoEncoder


class NullAttention(SparseAutoEncoder):
    """One feature with a tiny activation (attribution needs an active feature per module) and a zero
    decoder: it carries no influence, and the error is the true attention output."""

    def __init__(self, model: Any, layer: int):
        d_model = model.cfg.d_model
        cfg = SAEConfig(
            hook_point_in=f"blocks.{layer}.ln1.hook_normalized",
            hook_point_out=f"blocks.{layer}.hook_attn_out",
            d_model=d_model,
            expansion_factor=1 / d_model,  # d_sae = 1
            act_fn="topk",
            top_k=1,
            norm_activation="inference",
            use_decoder_bias=False,
            device="meta",
            dtype=torch.float32,
        )
        super().__init__(cfg)
        self.layer = layer

    def encode(self, x: torch.Tensor, **kwargs: Any) -> torch.Tensor:  # type: ignore[override]
        # Active at the last position only. (A single node at position 0 looks like an identity
        # index to llamascopium's attribution, which then mishandles its shape.)
        # The 1 keeps it active when that input entry is exactly zero (the value never matters: the
        # decoder is zero, so the feature has no influence).
        last = torch.zeros_like(x[..., :1], dtype=torch.float32)
        last[..., -1, :] = 1e-6
        return self.hook_feature_acts((x[..., :1].float().abs() + 1) * last)

    def decode(self, feature_acts: torch.Tensor, **kwargs: Any) -> torch.Tensor:  # type: ignore[override]
        d = self.cfg.d_model
        return self.hook_reconstructed(feature_acts.expand(*feature_acts.shape[:-1], d) * 0)

    def forward(self, x: torch.Tensor, **kwargs: Any) -> torch.Tensor:  # type: ignore[override]
        return self.decode(self.encode(x))

    def decoder_vectors(self) -> torch.Tensor:
        return torch.zeros(1, self.cfg.d_model)


def null_attention_modules(model: Any) -> list[NullAttention]:
    return [NullAttention(model, layer) for layer in range(model.cfg.n_layers)]
