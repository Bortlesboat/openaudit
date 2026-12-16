"""BeFOND on SynthSAEBench-16k v2, width 4,096.

BeFOND (Bernoulli free-energy online natural-gradient dynamics) learns a linear
Gaussian decoder and infers a factorized Bernoulli posterior over binary latents.
It has no learned encoder: encode() runs BeFOND's posterior inference, 100 plain
ETD1 steps from the learned prior logits, and keeps each latent whose posterior
probability is above 0.5, multiplied by the norm of its decoder atom. W_dec holds
the unit-norm atoms, so decode(encode(x)) is the thresholded posterior-mean
reconstruction. This is the readout of BeFOND's own evaluator
(befond/evaluation/adapter.py, readout "posterior_threshold") and of its SAE Lens
port (docs/sae-lens-inference.md), without whitening: SynthSAEBench inputs are
used raw.

This file is the shared code, not an SAE. Each SAE is its own small file next to it
(befond_cap4_seed0.py and the others): it names its folder in the Hugging Face repo and
the sha256 of its weights, checks this file's sha256, and calls load(). The weights load
from a fixed commit with torch.load(weights_only=True), and the settings (beta) from the
full training config in metadata.json.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math

import torch
import torch.nn.functional as F
from torch import nn

REPO = "chanind/befond-synth-sae-bench-16k-v2"
REVISION = "bb379983c4aac30a288da75feda01133f12a5a5f"  # the commit that holds every folder

STEPS = 100  # inference steps at evaluation, as in the paper's width-4,096 evaluation
BETA = 1.0  # BeFOND's default train.kl_beta, used when the bundle config does not set it


@contextlib.contextmanager
def _strict_fp32():
    """BeFOND runs in FP32 with TF32 off."""
    matmul, cudnn = torch.backends.cuda.matmul.allow_tf32, torch.backends.cudnn.allow_tf32
    torch.backends.cuda.matmul.allow_tf32 = torch.backends.cudnn.allow_tf32 = False
    try:
        with torch.autocast("cuda", enabled=False), torch.autocast("cpu", enabled=False):
            yield
    finally:
        torch.backends.cuda.matmul.allow_tf32, torch.backends.cudnn.allow_tf32 = matmul, cudnn


class BeFONDSAE(nn.Module):
    """BeFOND inference with the encode/decode/W_dec interface of an SAE."""

    def __init__(self, decoder, prior_logits, log_variance, bias=None, *, steps=STEPS,
                 beta=BETA, inference_h=math.inf, prior_retention=1.0):
        super().__init__()
        phi = decoder.detach().float()  # [d_model, d_sae]; each column is one atom
        if phi.ndim != 2 or prior_logits.shape != (phi.shape[1],):
            raise ValueError("decoder must be [d_model, d_sae] and prior_logits [d_sae]")
        norms = phi.norm(dim=0)
        if not (torch.isfinite(norms).all() and (norms > 0).all()):
            raise ValueError("every decoder atom must be finite and nonzero")
        precision = torch.exp(-log_variance.detach().float().reshape(-1))
        if precision.numel() not in (1, phi.shape[0]):
            raise ValueError("log_variance must be shared or one value per input dimension")
        bias = phi.new_zeros(phi.shape[0]) if bias is None else bias.detach().float().reshape(-1)
        self.steps, self.beta = int(steps), float(beta)
        self.prior_retention = float(prior_retention)
        h = float(inference_h)
        self.gain = 1 / self.beta if math.isinf(h) else -math.expm1(-self.beta * h) / self.beta
        # Each atom contiguous, the layout of BeFOND's reference inference.
        self.register_buffer("phi", phi.T.contiguous().T)
        self.register_buffer("prior_logits", prior_logits.detach().float())
        self.register_buffer("precision", precision)
        self.register_buffer("bias", bias)
        self.register_buffer("norms", norms)
        # Diagonal of the precision-weighted Gram matrix.
        self.register_buffer("gram_diag", (precision[:, None] * phi.square()).sum(0)
                             if precision.numel() > 1 else precision * phi.square().sum(0))
        self.register_buffer("W_dec", (phi / norms).T.contiguous())  # [d_sae, d_model], unit rows
        self.register_buffer("b_dec", bias.clone())

    @property
    def device(self):
        return self.W_dec.device

    @property
    def dtype(self):
        return self.W_dec.dtype

    def _backproject(self, y):
        if self.precision.numel() == 1:
            return (y @ self.phi) * self.precision
        return (y * self.precision) @ self.phi

    @torch.no_grad()
    def encode(self, x):
        shape = x.shape
        with _strict_fp32():
            x = x.reshape(-1, shape[-1]).to(self.phi)
            drive = self._backproject(x - self.bias)
            u0 = self.prior_logits.expand(len(x), -1)
            u = u0
            for _ in range(self.steps):
                ref = u if self.prior_retention == 1 else (
                    self.prior_retention * u + (1 - self.prior_retention) * u0)
                p, q = torch.exp(-F.softplus(-u)), torch.exp(-F.softplus(u))
                direction = drive - self._backproject(p @ self.phi.T) - self.beta * (u - ref)
                u = u + self.gain * (direction - 0.5 * self.gram_diag * (q - p))
            p = torch.exp(-F.softplus(-u))
            codes = p * (p > 0.5) * self.norms
        return codes.reshape(*shape[:-1], -1)

    def decode(self, codes):
        with _strict_fp32():
            return codes.to(self.W_dec) @ self.W_dec + self.b_dec

    def forward(self, x):
        return self.decode(self.encode(x))


def from_bundle(state, config, device="cpu", steps=STEPS):
    """Build the SAE from a BeFOND bundle: the model.pt state and its training config."""
    model = config.get("model", config)
    integrator = model.get("inference_integrator", "etd1")
    if integrator != "etd1" or model.get("t_inner", 1) != 1 or model.get("inference_prior_mix", "logit") != "logit":
        raise ValueError(f"unsupported inference settings: {integrator}, t_inner {model.get('t_inner')}")
    h = model.get("inference_h", math.inf)
    sae = BeFONDSAE(state["decoder"], state["prior_logits"], state["log_variance"], state.get("bias"),
                    steps=steps, beta=config.get("train", {}).get("kl_beta", BETA), inference_h=math.inf if h in ("inf", None) else float(h),
                    prior_retention=model.get("inference_prior_retention", 1.0))
    return sae.to(device).eval()


def load(folder, weights_sha256, device="cpu"):
    """Load the SAE in `folder` of REPO at REVISION, after checking the sha256 of its model.pt."""
    from huggingface_hub import hf_hub_download

    weights = hf_hub_download(REPO, f"{folder}/model.pt", revision=REVISION)
    with open(weights, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if digest != weights_sha256:
        raise ValueError(f"{folder}/model.pt sha256 {digest} != {weights_sha256}")
    # metadata.json has the full training config: the model settings and train.kl_beta.
    with open(hf_hub_download(REPO, f"{folder}/metadata.json", revision=REVISION)) as f:
        config = json.load(f)["config"]
    state = torch.load(weights, map_location="cpu", weights_only=True)
    return from_bundle(state, config, device)
