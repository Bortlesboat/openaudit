#!/usr/bin/env python
"""Signed depth profile: how a replacement spreads the target logits' linear effect over layers,
against the real model.

Attribution's linearization: attention patterns and norm scales frozen, the BOS position held
constant, the target T = the top logits covering 95% of probability (at most 10), demeaned and
weighted by probability. With y_L the true MLP output at layer L (positions after BOS):

  direct_L  y_L . dT/dy_L with every MLP output held fixed: paths through attention and the residual
            stream only. Signed, so it does not depend on how y_L is split into nodes.
  total_L   y_L . dT/dy_L through everything downstream: the real MLPs for the real model, the
            replacement's features (errors held constant, as in a graph) for a replacement.

A replacement's nodes are assigned to the layer they read from. Per layer a per-layer replacement's
features, error, biases and skip path sum to y_L, so its direct_L equals the real model's exactly
(the null test); a cross-layer transcoder's write into a later layer counts at its read layer.
*_feat: the features' part alone (no error, bias or skip path).

  .venv/bin/python eval/layer_effects.py --replacement transcoders:runs/plt --out runs/effects/plt
  python eval/layer_effects.py --clt mntss/clt-gemma-2-2b-426k --out runs/effects/public-clt  # circuit-tracer venv
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def targets(logits, prob: float = 0.95, n_max: int = 10):
    import torch

    p = logits.float().softmax(-1)
    top = p.topk(n_max)
    keep = (top.values.cumsum(0) - top.values) < prob
    return top.indices[keep], top.values[keep]


def layer_of(m) -> int:
    for attr in ("hook_point_in",):
        h = getattr(getattr(m, "cfg", None), attr, None)
        if h:
            return int(re.search(r"blocks\.(\d+)\.", h).group(1))
    return int(m.layer)


class Runner:
    """Forward/backward passes with frozen attention and norms; deltas added at every hook_mlp_out."""

    def __init__(self, model):
        self.model = model
        self.L = model.cfg.n_layers
        names = list(model.hook_dict.keys())
        self.freeze = [(n, lambda x, hook: x.detach()) for n in names
                       if n.endswith("hook_scale") or n.endswith("attn.hook_pattern")]
        assert self.freeze, "no norm-scale / attention-pattern hooks to freeze"

    def grads(self, toks, mlp_hook, extra=()):
        """dT/d(delta_L) for every layer, with mlp_hook(l, y, delta) giving each hook_mlp_out's value."""
        import torch

        m = self.model
        deltas = [None] * self.L
        ys = [None] * self.L

        def out(y, hook, l):
            d = torch.zeros_like(y, requires_grad=True)
            deltas[l] = d
            ys[l] = y.detach()
            return mlp_hook(l, y, d)

        hooks = self.freeze + list(extra) + [(f"blocks.{l}.hook_mlp_out", lambda y, hook, l=l: out(y, hook, l))
                                             for l in range(self.L)]
        with torch.enable_grad():
            logits = m.run_with_hooks(toks, fwd_hooks=hooks)
            idx, w = targets(logits[0, -1].detach())
            last = logits[0, -1].float()
            T = (w * (last[idx] - last.mean())).sum()
            T.backward()
        return [d.grad[0, 1:].float() for d in deltas], [y[0, 1:].float() for y in ys], float(T)


def real_profiles(run: Runner, toks):
    jd, ys, T = run.grads(toks, lambda l, y, d: y.detach() + d)  # direct: MLP outputs fixed
    gr, _, _ = run.grads(toks, lambda l, y, d: y + d)  # total: through the real MLPs
    direct = [float((ys[l] * jd[l]).sum()) for l in range(run.L)]
    total = [float((ys[l] * gr[l]).sum()) for l in range(run.L)]
    return jd, ys, T, direct, total


def per_layer_profiles(run: Runner, toks, mods, jd, ys):
    """Per-layer replacement (one module per layer, read at ln2 and written to hook_mlp_out)."""
    import torch

    by_layer = {layer_of(m): m for m in mods}
    assert sorted(by_layer) == list(range(run.L)), sorted(by_layer)
    stash, feat = {}, [None] * run.L

    def on_in(x, hook, l):
        stash[l] = x
        return x

    def on_out(l, y, d):
        mod = by_layer[l]
        x = stash[l]
        acts = mod.encode(x.to(torch.float32))
        rec = mod.decode(acts).to(y.dtype)
        base = mod.decode(torch.zeros_like(acts)).to(y.dtype)  # biases (+ skip path), no features
        feat[l] = (rec - base)[0, 1:].detach().float()
        return rec + (y - rec).detach() + d

    ins = [(f"blocks.{l}.ln2.hook_normalized", lambda x, hook, l=l: on_in(x, hook, l)) for l in range(run.L)]
    g, _, _ = run.grads(toks, on_out, ins)
    return {"direct": [float((ys[l] * jd[l]).sum()) for l in range(run.L)],
            "direct_feat": [float((feat[l] * jd[l]).sum()) for l in range(run.L)],
            "total": [float((ys[l] * g[l]).sum()) for l in range(run.L)],
            "total_feat": [float((feat[l] * g[l]).sum()) for l in range(run.L)], "_grad": g}


def clt_profiles(run: Runner, toks, clt, jd, ys):
    """Cross-layer transcoder (circuit-tracer): features counted at the layer they read from."""
    import torch

    L = run.L
    state = {"out": [None] * L, "contrib": {}}

    def on_in(x, hook, i):
        f = clt.encode_layer(x[0].to(clt.dtype), i)
        f = torch.cat([torch.zeros_like(f[:1]), f[1:]])  # BOS: no features (constant)
        idx = f.detach().abs().sum(0).nonzero()[:, 0]
        if len(idx):
            dec = clt._get_decoder_vectors(i, idx.cpu())  # (n, L - i, d_model)
            for k in range(L - i):
                c = (f[:, idx] @ dec[:, k])[None]
                state["contrib"][(i, i + k)] = c[0, 1:].detach().float()
                state["out"][i + k] = c if state["out"][i + k] is None else state["out"][i + k] + c
        return x

    def on_out(j, y, d):
        r = state["out"][j]
        b = clt.b_dec[j]
        r = (torch.zeros_like(y) if r is None else r.to(y.dtype)) + b.to(y.dtype)
        if clt.W_skip is not None:
            r = r + (state["x"][j].to(clt.dtype) @ clt.W_skip[j]).to(y.dtype)
        return r + (y - r).detach() + d

    def keep_x(x, hook, i):
        state.setdefault("x", {})[i] = x
        return on_in(x, hook, i)

    ins = [(f"blocks.{l}.{clt.feature_input_hook}", lambda x, hook, l=l: keep_x(x, hook, l)) for l in range(L)]
    g, _, _ = run.grads(toks, on_out, ins)
    C = state["contrib"]
    zero = torch.zeros_like(ys[0])
    write = [sum((C[(i, j)] for i in range(j + 1) if (i, j) in C), zero) for j in range(L)]  # features into j
    res = {}
    for name, G in (("direct", jd), ("total", g)):
        feat = [sum((float((C[(i, j)] * G[j]).sum()) for j in range(i, L) if (i, j) in C), 0.0) for i in range(L)]
        rest = [float(((ys[j] - write[j]) * G[j]).sum()) for j in range(L)]  # error + bias + skip, at j
        res[name] = [feat[l] + rest[l] for l in range(L)]
        res[name + "_feat"] = feat
    res["_grad"] = g
    return res


def deviation(v, r) -> float:
    return sum(abs(a - b) for a, b in zip(v, r)) / max(sum(abs(b) for b in r), 1e-9)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--replacement", help="a per-layer replacement spec, as run_eval.py (MLP-only)")
    g.add_argument("--clt", help="a circuit-tracer CLT (HF id or a clt_to_circuit_tracer.py folder)")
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
        from run_eval import load_replacement

        model = load_model(LanguageModelConfig(model_name="google/gemma-2-2b", device="cuda", dtype=torch.float32,
                                               backend="transformer_lens"))
        model.eval()
        for p in model.parameters():
            p.requires_grad_(False)
        mods = load_replacement(args.replacement, model, args.top_k, "half", "cuda", torch.float32)
        for m in mods:  # gradients are only wanted with respect to the activations
            for q in m.parameters():
                q.requires_grad_(False)
    run = Runner(model)
    prompts = json.loads(args.prompts.read_text())["prompts"][: args.limit]
    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for p in prompts:
        toks = model.to_tokens(p["prompt"])
        jd, ys, T, r_direct, r_total = real_profiles(run, toks)
        prof = clt_profiles(run, toks, clt, jd, ys) if args.clt else per_layer_profiles(run, toks, mods, jd, ys)
        prof = {k: v for k, v in prof.items() if not k.startswith("_")}
        rows.append({"id": p.get("id"), "T": T, "real_direct": r_direct, "real_total": r_total, **prof})
        print(f"[effects] {p.get('id')}: T {T:.2f} direct dev {deviation(prof['direct'], r_direct):.3f} "
              f"total dev {deviation(prof['total'], r_total):.3f}", flush=True)
    with (args.out / "effects.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    L = run.L
    pool = lambda k: [sum(r[k][l] for r in rows) for l in range(L)]  # noqa: E731
    early = lambda v: sum(v[:3]) / sum(v) if abs(sum(v)) > 1e-9 else float("nan")  # noqa: E731
    summ = {"replacement": args.clt or args.replacement, "n_prompts": len(rows)}
    for k, ref in (("direct", "real_direct"), ("direct_feat", "real_direct"), ("total", "real_total"),
                   ("total_feat", "real_total")):
        summ[k] = {"pooled_deviation": deviation(pool(k), pool(ref)),
                   "median_prompt_deviation": statistics.median(deviation(r[k], r[ref]) for r in rows),
                   "early_share": early(pool(k)), "real_early_share": early(pool(ref)),
                   "sum_over_real": sum(pool(k)) / sum(pool(ref)), "pooled": pool(k), "real_pooled": pool(ref)}
    (args.out / "summary.json").write_text(json.dumps(summ, indent=2))
    for k in ("direct", "direct_feat", "total", "total_feat"):
        s = summ[k]
        print(f"[effects] {k}: deviation pooled {s['pooled_deviation']:.3f} median {s['median_prompt_deviation']:.3f}; "
              f"early share {s['early_share']:.3f} (real {s['real_early_share']:.3f}); sum/real {s['sum_over_real']:.3f}")


if __name__ == "__main__":
    main()
