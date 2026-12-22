"""A cross-layer transcoder (circuit-tracer format, from clt_to_circuit_tracer.py) as llamascopium
replacement modules, so the CLT can be scored with llamascopium's attribution, alongside Lorsa.

llamascopium splices in modules that each read one hook point and write one (apply_saes). The CLT
becomes one such module per layer L: it encodes at blocks.L.ln2.hook_normalized (ReLU, then TopK
per layer), and at blocks.L.hook_mlp_out it writes the decoded features of every layer up to L.
The layers share the feature activations of one forward pass: each module's activations are the
tensor returned by its hook_feature_acts, which attribution swaps for a leaf, so a feature at layer
S gets a direct edge into every later layer's output, as in circuit-tracer. The error node at layer
L is the true MLP output minus all of those writes. Features are keyed by the layer they read from.

The decoders (float32, about 54 GB for Gemma 2 2B with 16k features per layer) stay on disk,
memory-mapped: each forward pass reads only the rows of the features active in it.

  run_eval.py --replacement clt:runs/ct-format/clt-150M
  run_eval.py --replacement clt:runs/ct-format/clt-150M+transcoders:<lorsa run>/gpu0+...
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
import torch

from llamascopium.models.sae import SAEConfig, SparseAutoEncoder


def _memmap(path: Path, key: str) -> np.memmap:
    """A safetensors tensor as a read-only memory map (float32 only)."""
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        header = json.loads(f.read(n))
    meta = header[key]
    assert meta["dtype"] == "F32", meta["dtype"]
    start, end = meta["data_offsets"]
    return np.memmap(path, dtype=np.float32, mode="r", offset=8 + n + start, shape=tuple(meta["shape"]))


class _Shared:
    """State shared by the layers of one CLT within a forward pass."""

    def __init__(self, n_layers: int):
        self.acts: list[torch.Tensor | None] = [None] * n_layers  # hook_feature_acts outputs
        self.idx: list[torch.Tensor | None] = [None] * n_layers  # active feature ids per source layer
        self.rows: list[torch.Tensor | None] = [None] * n_layers  # (k, n_targets, d) decoder rows
        self.dense: list[list[torch.Tensor]] | None = None  # dense[src][tgt - src]: (d_sae, d), pinned CPU


class CLTLayer(SparseAutoEncoder):
    def __init__(self, layer: int, n_layers: int, W_enc: torch.Tensor, b_enc: torch.Tensor, b_dec: torch.Tensor,
                 W_dec: np.memmap, top_k: int, shared: _Shared):
        d_sae, d_model = W_enc.shape
        cfg = SAEConfig(
            hook_point_in=f"blocks.{layer}.ln2.hook_normalized",
            hook_point_out=f"blocks.{layer}.hook_mlp_out",
            d_model=d_model,
            expansion_factor=d_sae / d_model,
            act_fn="topk",
            top_k=top_k,
            norm_activation="inference",
            use_decoder_bias=False,
            device="meta",  # the dense parameters are never used
            dtype=torch.float32,
        )
        super().__init__(cfg)
        self.layer, self.n_layers, self.k = layer, n_layers, top_k
        # Plain tensors, not parameters: llamascopium mounts the module inside the model.
        object.__setattr__(self, "W_enc_t", W_enc)
        object.__setattr__(self, "b_enc_t", b_enc)
        object.__setattr__(self, "b_dec_t", b_dec)
        object.__setattr__(self, "W_dec_mm", W_dec)
        object.__setattr__(self, "shared", shared)

    def encode(self, x: torch.Tensor, **kwargs: Any) -> torch.Tensor:  # type: ignore[override]
        W = self.W_enc_t
        z = torch.relu(x.to(W.dtype) @ W.T + self.b_enc_t)
        v, i = z.topk(self.k, dim=-1)
        acts = torch.zeros_like(z).scatter(-1, i, v)
        acts = self.hook_feature_acts(acts)
        s = self.shared
        if self.layer == 0:  # a new forward pass
            s.acts = [None] * self.n_layers
            s.idx = [None] * self.n_layers
            s.rows = [None] * self.n_layers
        s.acts[self.layer] = acts
        if s.dense is not None:
            return acts
        idx = torch.unique(i.reshape(-1))
        s.idx[self.layer] = idx
        rows = np.asarray(self.W_dec_mm[np.sort(idx.cpu().numpy())])  # (k, n_layers - layer, d)
        s.rows[self.layer] = torch.from_numpy(rows).to(device=W.device, dtype=W.dtype)
        return acts

    def decode(self, feature_acts: torch.Tensor, **kwargs: Any) -> torch.Tensor:  # type: ignore[override]
        s, t = self.shared, self.layer
        assert s.acts[t] is not None and feature_acts.shape == s.acts[t].shape
        out = None
        for src in range(t + 1):
            acts = feature_acts if src == t else s.acts[src]
            if s.dense is not None:
                w = s.dense[src][t - src].to(acts.device, non_blocking=True)
                term = (acts.to(w.dtype) @ w).float()
                out = term if out is None else out + term
                continue
            idx = s.idx[src]  # sorted by torch.unique, as the rows
            w = s.rows[src][:, t - src]  # (k, d)
            term = acts[..., idx] @ w
            out = term if out is None else out + term
        out = out.to(self.b_dec_t.dtype) + self.b_dec_t
        return self.hook_reconstructed(out)

    def forward(self, x: torch.Tensor, **kwargs: Any) -> torch.Tensor:  # type: ignore[override]
        return self.decode(self.encode(x))


def _meta(path: Path) -> dict[str, Any]:
    """meta.json from clt_to_circuit_tracer.py, or the circuit-tracer config.yaml (as in the weights repo)."""
    if (path / "meta.json").exists():
        return json.loads((path / "meta.json").read_text())
    cfg = dict(line.split(": ", 1) for line in (path / "config.yaml").read_text().splitlines() if ": " in line)
    assert cfg.get("model_kind") == "cross_layer_transcoder", cfg
    return {
        "clt": True,
        "n_layers": len(list(path.glob("W_enc_*.safetensors"))),
        "top_k": int(cfg["k"]),
        "feature_input_hook": cfg["feature_input_hook"],
        "feature_output_hook": cfg["feature_output_hook"],
    }


def clt_modules(path: str | Path, device: str = "cuda", dtype: torch.dtype = torch.bfloat16,
                dense: bool = False) -> list[CLTLayer]:
    """dense: hold every decoder in pinned CPU memory (bfloat16, about 27 GB for Gemma 2 2B) and copy
    each to the GPU whole, rather than gathering the active rows from disk. For long inputs (e.g.
    substitution over 1k-token windows), where most features are active somewhere in the batch."""
    from safetensors.torch import load_file

    path = Path(path)
    meta = _meta(path)
    assert meta["clt"] and meta["feature_input_hook"] == "ln2.hook_normalized", meta
    L = meta["n_layers"]
    shared = _Shared(L)
    mods = []
    for i in range(L):
        e = load_file(str(path / f"W_enc_{i}.safetensors"), device=device)
        W_dec = _memmap(path / f"W_dec_{i}.safetensors", f"W_dec_{i}")
        assert W_dec.shape[1] == L - i, W_dec.shape
        mods.append(CLTLayer(i, L, e[f"W_enc_{i}"].to(dtype), e[f"b_enc_{i}"].to(dtype), e[f"b_dec_{i}"].to(dtype),
                             W_dec, meta["top_k"], shared))
        if dense:
            if shared.dense is None:
                shared.dense = []
            shared.dense.append([torch.from_numpy(np.ascontiguousarray(W_dec[:, j])).to(torch.bfloat16).pin_memory()
                                 for j in range(L - i)])
    return mods
