#!/usr/bin/env python
"""Causal layer-ablation agreement: does a replacement's graph predict what ablating each MLP layer
does to the target logits?

Per prompt and layer L, the real change: ablate MLP L's output (zero, or the mean over the prompts'
tokens) at every position after BOS in the real model, run it as is, and measure the change in
T = the top logits covering 95% of probability (at most 10), demeaned and probability-weighted (the
targets attribution explains). The graph's prediction is the linear one an attribution graph
makes: remove every node credited to layer L (features read at L with all their writes, L's error,
bias and skip path) and sum their effects along all paths, with attention patterns, norm scales and
the other errors frozen. For a per-layer replacement L's nodes sum to MLP L's output; a cross-layer
transcoder's features read at L also carry what they write into later layers.

Agreement per prompt, across layers: the correlation of predicted and real changes, and
1 - sum|pred - real| / sum|real|. "real-linear" is the real model's own linear prediction (the
same frozen-attention linearization through the real MLPs): the ceiling for any graph.

  .venv/bin/python eval/layer_ablation.py --replacement transcoders:runs/plt --out runs/ablation/plt
  python eval/layer_ablation.py --clt mntss/clt-gemma-2-2b-426k --out runs/ablation/public-clt  # circuit-tracer venv
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from layer_effects import Runner, clt_profiles, per_layer_profiles, real_profiles, targets  # noqa: E402


def target_value(model, toks, hooks, idx, w) -> float:
    import torch

    with torch.no_grad():
        last = model.run_with_hooks(toks, fwd_hooks=hooks)[0, -1].float()
    return float((w * (last[idx] - last.mean())).sum())


def corr(a, b) -> float:
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return float("nan")
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5


def l1_agree(p, r) -> float:
    return 1 - sum(abs(a - b) for a, b in zip(p, r)) / max(sum(abs(b) for b in r), 1e-9)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--replacement", help="a per-layer replacement spec, as run_eval.py (MLP-only)")
    g.add_argument("--clt", help="a circuit-tracer CLT (HF id or a clt_to_circuit_tracer.py folder)")
    ap.add_argument("--real-only", action="store_true", help="only the real model's linear prediction")
    ap.add_argument("--prompts", type=Path, default=HERE.parent / "runs" / "prompts-hybrid.json")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--top-k", type=int, default=64)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    import torch

    if args.clt:
        from clt_reference import load

        model = load(args.clt, torch.float32)
        clt = model.transcoders
    else:
        from llamascopium import LanguageModelConfig, load_model

        model = load_model(LanguageModelConfig(model_name="google/gemma-2-2b", device="cuda", dtype=torch.float32,
                                               backend="transformer_lens"))
        model.eval()
        for p in model.parameters():
            p.requires_grad_(False)
        mods = []
        if args.replacement and not args.real_only:
            from run_eval import load_replacement

            mods = load_replacement(args.replacement, model, args.top_k, "half", "cuda", torch.float32)
            for m in mods:
                for q in m.parameters():
                    q.requires_grad_(False)
    run = Runner(model)
    L = run.L
    prompts = json.loads(args.prompts.read_text())["prompts"][: args.limit]
    toks_all = [model.to_tokens(p["prompt"]) for p in prompts]

    # Mean ablation value: each layer's MLP output averaged over the prompts' tokens after BOS.
    sums, n = [0] * L, 0
    with torch.no_grad():
        for toks in toks_all:
            _, cache = model.run_with_cache(toks, names_filter=lambda h: h.endswith("hook_mlp_out"))
            for l in range(L):
                sums[l] = sums[l] + cache[f"blocks.{l}.hook_mlp_out"][0, 1:].float().sum(0)
            n += toks.shape[1] - 1
    mu = [s / n for s in sums]

    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for p, toks in zip(prompts, toks_all):
        with torch.no_grad():
            idx, w = targets(model(toks)[0, -1].float())
        T0 = target_value(model, toks, [], idx, w)
        real = {}
        for kind in ("zero", "mean"):
            vals = []
            for l in range(L):
                def abl(y, hook, l=l, kind=kind):
                    y = y.clone()
                    y[:, 1:] = 0 if kind == "zero" else mu[l].to(y.dtype)
                    return y
                vals.append(target_value(model, toks, [(f"blocks.{l}.hook_mlp_out", abl)], idx, w) - T0)
            real[kind] = vals
        jd, ys, T, _, _ = real_profiles(run, toks)
        gr_real, _, _ = run.grads(toks, lambda l, y, d: y + d)  # through the real MLPs
        preds = {"real-linear": gr_real}
        node_out = {"real-linear": ys}  # what removing layer l's nodes takes away, per layer it lands on
        if not args.real_only:
            prof = clt_profiles(run, toks, clt, jd, ys) if args.clt else per_layer_profiles(run, toks, mods, jd, ys)
            preds["graph"] = prof["_grad"]
        row = {"id": p.get("id"), "T": T0, "real_zero": real["zero"], "real_mean": real["mean"]}
        for name, G in preds.items():
            if name == "graph" and args.clt:
                tot = prof["total"]  # effect of every node read at l (CLT: all their writes), linear
            else:
                tot = [float((ys[l] * G[l]).sum()) for l in range(L)]
            # zero-ablation removes the nodes (-tot); mean ablation then adds the mean back at layer l
            row[f"{name}_zero"] = [-t for t in tot]
            row[f"{name}_mean"] = [-t + float((mu[l].to(G[l].dtype)[None] * G[l]).sum()) for l, t in enumerate(tot)]
        rows.append(row)
        msg = " ".join(f"{k} r={corr(row[k + '_zero'], row['real_zero']):.2f}"
                       for k in preds)
        print(f"[ablation] {p.get('id')}: T {T0:.2f} {msg}", flush=True)
    with (args.out / "ablation.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    summ = {"replacement": args.clt or args.replacement, "n_prompts": len(rows)}
    for name in ("real-linear",) + (() if args.real_only else ("graph",)):
        for kind in ("zero", "mean"):
            cs = [corr(r[f"{name}_{kind}"], r[f"real_{kind}"]) for r in rows]
            ls = [l1_agree(r[f"{name}_{kind}"], r[f"real_{kind}"]) for r in rows]
            pooled_p = [sum(r[f"{name}_{kind}"][l] for r in rows) for l in range(L)]
            pooled_r = [sum(r[f"real_{kind}"][l] for r in rows) for l in range(L)]
            cs_ok = [c for c in cs if c == c]
            summ[f"{name}_{kind}"] = {
                "corr_median": statistics.median(cs_ok) if cs_ok else None, "corr_mean": statistics.mean(cs_ok) if cs_ok else None,
                "l1_agree_median": statistics.median(ls), "l1_agree_mean": statistics.mean(ls),
                "l1_agree_clipped_mean": statistics.mean(max(0.0, x) for x in ls),
                "pooled_corr": corr(pooled_p, pooled_r), "pooled_l1_agree": l1_agree(pooled_p, pooled_r),
                "pooled": pooled_p, "real_pooled": pooled_r}
            s = summ[f"{name}_{kind}"]
            print(f"[ablation] {name} {kind}: corr median {s['corr_median']:.3f}; 1-L1 median {s['l1_agree_median']:.3f} "
                  f"clipped mean {s['l1_agree_clipped_mean']:.3f}; pooled corr {s['pooled_corr']:.3f} "
                  f"1-L1 {s['pooled_l1_agree']:.3f}")
    (args.out / "summary.json").write_text(json.dumps(summ, indent=2))


if __name__ == "__main__":
    main()
