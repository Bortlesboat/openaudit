#!/usr/bin/env python
"""Make the eval's prompt set: natural text from held-out Pile documents, plus task prompts.

- natural: --n-natural snippets from the test split of monology/pile-uncopyrighted (test.jsonl.zst;
  training reads only its train split). Each takes a random document and cuts it at a random point
  to 8-16 tokens (longer prompts have more active features than the 10k cap keeps); the target is the model's own top
  prediction. Fixed seed, so the same set comes back every time.
- task: the candidates in task_prompts.py, kept only if the model's top prediction is the intended
  token with probability above --min-prob.

Every prompt gets a length bucket (tokens without BOS), so results can be reported per part,
category and length.

  .venv/bin/python eval/make_prompts.py --mix hybrid --out eval/prompts-v1.json
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

NATURAL_SOURCE = {"dataset": "monology/pile-uncopyrighted", "split": "test", "file": "test.jsonl.zst"}
BUCKETS = [(1, 8), (9, 16), (17, 32), (33, 10**9)]


def bucket(n: int) -> str:
    for lo, hi in BUCKETS:
        if lo <= n <= hi:
            return f"{lo}-{hi}" if hi < 10**9 else f"{lo}+"
    return "0"


def top1(model, prompt: str):
    import torch

    tokens = model.to_tokens(prompt)  # with BOS
    with torch.no_grad():
        probs = model(tokens)[0, -1].float().softmax(-1)
    p, i = probs.max(-1)
    return int(tokens.shape[1] - 1), int(i), float(p)


def natural(model, n: int, seed: int, min_len: int, max_len: int) -> list[dict]:
    from datasets import load_dataset

    rng = random.Random(seed)
    ds = load_dataset(NATURAL_SOURCE["dataset"], data_files={"test": NATURAL_SOURCE["file"]}, split="test",
                      streaming=True).shuffle(seed=seed, buffer_size=10_000)
    tok = model.tokenizer
    out: list[dict] = []
    for doc in ds:
        ids = tok(doc["text"], add_special_tokens=False)["input_ids"]
        if len(ids) < max_len + 1:
            continue
        length = rng.randint(min_len, max_len)
        start = rng.randint(0, min(len(ids) - length - 1, 2000))
        prompt = tok.decode(ids[start : start + length])
        n_tok, i, p = top1(model, prompt)
        if n_tok < min_len:  # decoding and re-tokenizing can merge tokens
            continue
        out.append({"part": "natural", "category": doc.get("meta", {}).get("pile_set_name", "pile"),
                    "prompt": prompt, "target": tok.decode([i]), "top1_prob": round(p, 4), "n_tokens": n_tok,
                    "length_bucket": bucket(n_tok)})
        if len(out) >= n:
            break
    return out


def tasks(model, min_prob: float) -> tuple[list[dict], list[dict]]:
    from task_prompts import TASKS

    kept, dropped = [], []
    for cat, items in TASKS.items():
        for prompt, want in items:
            n_tok, i, p = top1(model, prompt)
            got = model.tokenizer.decode([i])
            row = {"part": "task", "category": cat, "prompt": prompt, "target": got, "intended": want,
                   "top1_prob": round(p, 4), "n_tokens": n_tok, "length_bucket": bucket(n_tok)}
            ok = got.strip() != "" and want.startswith(got.strip()) and p > min_prob
            (kept if ok else dropped).append(row)
    return kept, dropped


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", default="hybrid", choices=["hybrid", "task", "natural"])
    ap.add_argument("--n-natural", type=int, default=200)
    ap.add_argument("--min-len", type=int, default=8)
    ap.add_argument("--max-len", type=int, default=16)
    ap.add_argument("--min-prob", type=float, default=0.3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    import torch

    from llamascopium import LanguageModelConfig, load_model

    model = load_model(LanguageModelConfig(model_name="google/gemma-2-2b", device="cuda", dtype=torch.bfloat16,
                                           backend="transformer_lens"))
    prompts: list[dict] = []
    dropped: list[dict] = []
    if args.mix in ("hybrid", "task"):
        kept, dropped = tasks(model, args.min_prob)
        prompts += kept
    if args.mix in ("hybrid", "natural"):
        prompts += natural(model, args.n_natural, args.seed, args.min_len, args.max_len)
    for i, p in enumerate(prompts):
        p["id"] = f"{p['part']}-{i:04d}"
    args.out.write_text(json.dumps({
        "settings": vars(args) | {"out": str(args.out)},
        "natural_source": NATURAL_SOURCE if args.mix in ("hybrid", "natural") else None,
        "prompts": prompts,
        "dropped_tasks": dropped,
    }, indent=1, ensure_ascii=False, default=str))
    by_cat: dict[str, int] = {}
    for p in prompts:
        by_cat[p["category"] if p["part"] == "task" else "natural"] = by_cat.get(
            p["category"] if p["part"] == "task" else "natural", 0) + 1
    print(f"[prompts] {len(prompts)} prompts ({len(dropped)} task prompts dropped): {by_cat}")


if __name__ == "__main__":
    main()
