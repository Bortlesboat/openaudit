#!/usr/bin/env python
"""Substitution KL and top-1 agreement on the graph prompts, with every layer's MLP output replaced at
once (no error terms), as error_stats.py measures them on Pile windows.

For each prompt (BOS + prompt, as the graphs use), at every position after BOS: KL(clean || spliced)
of the next-token distribution and whether the two top predictions agree. Writes per-prompt rows:
the mean over those positions, and the final position (the one the graph explains) on its own.

  .venv/bin/python eval/kl_prompts.py --replacement transcoders:<plt> --prompts runs/prompts-hybrid.json --out x.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--replacement", required=True)
    ap.add_argument("--prompts", type=Path, required=True)
    ap.add_argument("--top-k", type=int, default=64)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    os.environ.setdefault("NEURON_POST_SCALE", "recon")  # as error_stats.py

    import torch
    import torch.nn.functional as F
    from llamascopium import LanguageModelConfig, load_model
    from run_eval import load_replacement

    model = load_model(LanguageModelConfig(model_name="google/gemma-2-2b", device="cuda", dtype=torch.bfloat16,
                                           backend="transformer_lens"))
    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    L = model.cfg.n_layers
    mods = load_replacement(args.replacement, model, args.top_k, "half", "cuda", torch.float32)
    assert len(mods) == L

    # Same splice as error_stats.py (mlp_hooks), at every layer.
    def recon(l: int, x: torch.Tensor) -> torch.Tensor:
        m = mods[l]
        return m.decode(m.encode(x.float())).to(x.dtype)

    def hooks():
        if hasattr(mods[0], "shared"):
            h = [(f"blocks.{l}.ln2.hook_normalized", lambda x, hook, l=l: (mods[l].encode(x.float()), x)[1])
                 for l in range(L)]
            h += [(f"blocks.{l}.hook_mlp_out", lambda y, hook, l=l: mods[l].decode(mods[l].shared.acts[l]).to(y.dtype))
                  for l in range(L)]
            return h
        stash: dict[int, torch.Tensor] = {}
        h = []
        for l in range(L):
            h.append((f"blocks.{l}.ln2.hook_normalized", lambda x, hook, l=l: stash.__setitem__(l, x)))
            h.append((f"blocks.{l}.hook_mlp_out", lambda y, hook, l=l: recon(l, stash[l])))
        return h

    prompts = json.loads(args.prompts.read_text())["prompts"]
    rows = []
    with torch.no_grad():
        for p in prompts:
            toks = model.to_tokens(p["prompt"])  # BOS + prompt
            assert toks[0, 0] == model.tokenizer.bos_token_id
            clean = F.log_softmax(model(toks)[0, 1:].float(), -1)  # positions after BOS
            spl = F.log_softmax(model.run_with_hooks(toks, fwd_hooks=hooks())[0, 1:].float(), -1)
            kl = (clean.exp() * (clean - spl)).sum(-1)
            top1 = spl.argmax(-1).eq(clean.argmax(-1)).float()
            rows.append({"id": p["id"], "part": p.get("part"), "category": p.get("category"), "n": int(kl.numel()),
                         "kl_mean": float(kl.mean()), "top1_mean": float(top1.mean()),
                         "kl_final": float(kl[-1]), "top1_final": float(top1[-1]),
                         "clean_top": model.tokenizer.decode([int(clean[-1].argmax())])})
    mean = lambda k: sum(r[k] for r in rows) / len(rows)
    summary = {k: mean(k) for k in ("kl_mean", "top1_mean", "kl_final", "top1_final")}
    print("[kl-prompts]", args.replacement, {k: round(v, 4) for k, v in summary.items()}, flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"replacement": args.replacement, "env": {
        k: os.environ.get(k) for k in ("NEURON_POST_SCALE", "NEURON_FIXED_SCALE")}, "summary": summary,
        "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
