#!/usr/bin/env python
"""Per-layer constant for NEURON_POST_SCALE=fixed: the mean over Pile training tokens of the scale Gemma's
post-MLP norm applies to the real MLP output, 1 / rms(h). BOS positions excluded.

  .venv/bin/python eval/post_scale.py --out runs/neuron-post-scale.safetensors
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from safetensors.torch import save_file

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--tokens", type=int, default=131_072)
    args = ap.parse_args()

    import torch

    from llamascopium import LanguageModelConfig, load_model
    from train import packed_windows

    model = load_model(LanguageModelConfig(model_name="google/gemma-2-2b", device="cuda", dtype=torch.bfloat16,
                                           backend="transformer_lens"))
    model.eval()
    n_layers = model.cfg.n_layers
    hooks = [f"blocks.{l}.ln2.hook_normalized" for l in range(n_layers)]
    total = torch.zeros(n_layers, dtype=torch.float64)
    cfg = {"dataset": {"path": "monology/pile-uncopyrighted", "split": "train", "text_column": "text",
                       "data_files": {"train": "train/29.jsonl.zst"}},
           "context_size": 1024, "model_batch_size": 4, "num_workers": 2}
    seen = 0
    with torch.no_grad():
        for tokens in packed_windows(cfg, model.tokenizer):
            _, cache = model.run_with_cache(tokens.cuda(), names_filter=hooks)
            keep = tokens.cuda().ne(model.tokenizer.bos_token_id)
            for l in range(n_layers):
                blk = model.blocks[l]
                mlp = blk.mlp
                x = cache[f"blocks.{l}.ln2.hook_normalized"][keep].float()
                if getattr(blk.ln2, "w", None) is not None:
                    x = x * blk.ln2.w.float()
                a = mlp.act_fn(x @ mlp.W_gate.float()) * (x @ mlp.W_in.float()) + mlp.b_in.float()
                h = a @ mlp.W_out.float() + mlp.b_out.float()
                total[l] += (1.0 / (h.pow(2).mean(-1) + blk.ln2_post.eps).sqrt()).double().sum().cpu()
            seen += int(keep.sum())
            del cache
            if seen >= args.tokens:
                break
    scale = (total / seen).float()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    save_file({"scale": scale.float().cpu().contiguous()}, str(args.out), metadata={"tokens": str(seen)})
    print(f"[post_scale] {seen:,} tokens:", [round(v, 3) for v in scale.tolist()])


if __name__ == "__main__":
    main()
