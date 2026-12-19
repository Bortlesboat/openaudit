#!/usr/bin/env python
"""Score a public cross-layer transcoder (circuit-tracer format) as a reference point.

Not one of our variants: the reference CLT was trained elsewhere, on other data, with JumpReLU
features read from hook_resid_mid, so it is reported apart from them. Our attribution
(llamascopium) does not support CLTs, so this uses circuit-tracer's own attribution and
compute_graph_scores, which eval/scores.py mirrors, with the same settings as run_eval.py
(bf16, up to 10k feature nodes, top logits covering 95% of probability, at most 10, no pruning).
Attention stays frozen and error-free (MLP-only); circuit-tracer has no attention error nodes.

Runs in an environment with circuit-tracer installed (not the training venv):

  python eval/clt_reference.py score --prompts runs/prompts-hybrid.json --out runs/clt-ref/score
  python eval/clt_reference.py score --keep-bos ...       # both BOS conventions, as run_eval.py
  python eval/clt_reference.py score --keep-bos --clt runs/ct-format/plt ...   # our transcoders,
                                                          # converted by to_circuit_tracer.py
  python eval/clt_reference.py stats --prompts runs/prompts-hybrid.json --out runs/clt-ref/stats

`stats` gives the same numbers as error_stats.py: next-token loss with every layer's MLP output
replaced (each layer's reconstruction built from the features of that layer and all earlier ones,
inside the replaced run), the mean loss with one layer replaced, and per prompt err_norm and
err_logit, with the error y - y_hat from the true inputs, as in the graph's error nodes.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

DEFAULT_CLT = "mntss/clt-gemma-2-2b-426k"


def converted_set(path: Path, dtype):
    """Our transcoders, converted by to_circuit_tracer.py (per-layer, a circuit-tracer TranscoderSet) or
    clt_to_circuit_tracer.py (cross-layer, a CrossLayerTranscoder with a per-layer ReLU + TopK)."""
    import torch
    from circuit_tracer.transcoder.activation_functions import TopK
    from circuit_tracer.transcoder.single_layer_transcoder import SingleLayerTranscoder, TranscoderSet
    from safetensors.torch import load_file

    class ReLUTopK(TopK):  # llamascopium applies ReLU before TopK
        def forward(self, x):
            return super().forward(torch.relu(x))

    meta = json.loads((path / "meta.json").read_text())
    if meta.get("clt"):
        from circuit_tracer.transcoder.cross_layer_transcoder import load_clt

        clt = load_clt(str(path), feature_input_hook=meta["feature_input_hook"],
                       feature_output_hook=meta["feature_output_hook"], scan_name=str(path),
                       device=torch.device("cuda"), dtype=dtype, lazy_decoder=True)
        clt.activation_function = ReLUTopK(meta["top_k"])
        # Gemma's ln2.hook_normalized comes out in float32; the CLT's weights are in `dtype`.
        for name in ("encode", "encode_layer", "encode_sparse"):
            f = getattr(clt, name)
            setattr(clt, name, lambda x, *a, _f=f, **k: _f(x.to(dtype), *a, **k))
        return clt
    tcs = {}
    for l in range(meta["n_layers"]):
        sd = load_file(str(path / f"layer_{l}.safetensors"))
        tc = SingleLayerTranscoder(sd["W_enc"].shape[1], sd["W_enc"].shape[0], ReLUTopK(meta["top_k"]), l,
                                   device=torch.device("cuda"), dtype=dtype)
        tc.load_state_dict({k: v.to(dtype) for k, v in sd.items()})
        tcs[l] = tc
    return TranscoderSet(tcs, feature_input_hook=meta["feature_input_hook"],
                         feature_output_hook=meta["feature_output_hook"], scan_name=str(path))


def own_layer_only(clt) -> None:
    """Count a cross-layer transcoder's writes into later layers as error: each feature decodes into the
    layer it reads from only, so the rest of each later layer's MLP output falls into its error node.
    Per-layer transcoders are unchanged by this; for a CLT it gives a lower bound on its replacement
    score that credits no computation to a layer other than the one where the model does it."""
    get = clt._get_decoder_vectors

    def own(layer_id, feat_ids=None):
        dec = get(layer_id, feat_ids).clone()  # (n, n_layers - layer_id, d_model)
        dec[:, 1:] = 0
        return dec

    clt._get_decoder_vectors = own


def load(clt: str, dtype, own_layer: bool = False):
    import torch
    from circuit_tracer import ReplacementModel

    if Path(clt).is_dir() and (Path(clt) / "meta.json").exists():
        model = ReplacementModel.from_pretrained_and_transcoders("google/gemma-2-2b", converted_set(Path(clt), dtype),
                                                                 dtype=dtype)
    else:
        model = ReplacementModel.from_pretrained("google/gemma-2-2b", clt, dtype=dtype, lazy_decoder=True)
    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    if own_layer:
        assert hasattr(model.transcoders, "b_dec") and model.transcoders.b_dec.dim() == 2, "--own-layer is for CLTs"
        own_layer_only(model.transcoders)
    return model


def read_prompts(path: Path, limit: int | None) -> tuple[list[dict], dict]:
    d = json.loads(path.read_text())
    prompts = [p if isinstance(p, dict) else {"prompt": p} for p in d["prompts"]]
    return prompts[:limit], d


def score(args) -> None:
    import torch
    from circuit_tracer import attribute
    from circuit_tracer.graph import compute_graph_scores
    from scores import scores_from_circuit_tracer

    model = load(args.clt, torch.bfloat16, args.own_layer)
    if args.keep_bos:
        # circuit-tracer zeroes features and errors at BOS (the BOS MLP output becomes a constant);
        # llamascopium, as in run_eval.py, keeps them, so the BOS error is an error node there.
        model.zero_positions = slice(0, 0)
    prompts, _ = read_prompts(args.prompts, args.limit)
    args.out.mkdir(parents=True, exist_ok=True)
    settings = {"clt": args.clt, "own_layer_only": args.own_layer, "prompts": str(args.prompts), "max_feature_nodes": args.max_feature_nodes,
                "max_n_logits": args.max_n_logits, "desired_logit_prob": args.desired_logit_prob,
                "batch_size": args.batch_size, "dtype": "bfloat16", "attribution": "circuit-tracer",
                "bos_features_and_error": "kept" if args.keep_bos else "zeroed (circuit-tracer default)"}
    rows = []
    with (args.out / "scores.jsonl").open("w") as f:
        for i, p in enumerate(prompts):
            torch.cuda.reset_peak_memory_stats()
            t0 = time.time()
            g = attribute(p["prompt"], model, max_n_logits=args.max_n_logits,
                          desired_logit_prob=args.desired_logit_prob, batch_size=args.batch_size,
                          max_feature_nodes=args.max_feature_nodes or None)
            rep, comp = compute_graph_scores(g)
            s = scores_from_circuit_tracer(g)
            assert abs(s.replacement - rep) < 1e-3 and abs(s.completeness - comp) < 1e-3, (s, rep, comp)
            row = {k: p.get(k) for k in ("id", "part", "category", "length_bucket", "target")}
            if args.keep_bos:
                z = scores_from_circuit_tracer(g, zero_bos=True)
                row.update({"bos_error_share": s.error_share_detail["bos"],
                            "replacement_score_bos_zeroed": z.replacement,
                            "completeness_score_bos_zeroed": z.completeness})
            # Depth profile with BOS as a constant (the graph already has BOS zeroed without --keep-bos).
            d = z if args.keep_bos else s
            row.update({"layer_influence_bos_zeroed": d.layer_influence, "layer_direct_bos_zeroed": d.layer_direct,
                        "layer_total_bos_zeroed": d.layer_total})
            row.update({"prompt": p["prompt"], "replacement_score": rep, "completeness_score": comp,
                        "n_active_features": int(g.active_features.shape[0]),
                        "n_selected_features": int(len(g.selected_features)),
                        "top_logits": [t.token_str for t in g.logit_targets],
                        "graph_s": round(time.time() - t0, 2),
                        "peak_gpu_mem_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2)})
            rows.append(row)
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(f"[clt] {i + 1}/{len(prompts)} replacement {rep:.3f} completeness {comp:.3f} "
                  f"({row['graph_s']}s, {row['n_active_features']} active, {row['peak_gpu_mem_gib']} GiB) "
                  f"{p['prompt'][:50]!r}", flush=True)
            del g
    summarize(rows, args.out, settings, model)


def summarize(rows: list[dict], out: Path, settings: dict, model=None) -> dict:
    import torch

    mean = lambda k: statistics.mean(r[k] for r in rows)  # noqa: E731
    summary = {"replacement": f"clt-reference:{settings.get('clt')}", "settings": settings,
               "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
               "n_prompts": len(rows), "replacement_score_mean": mean("replacement_score"),
               "replacement_score_median": statistics.median(r["replacement_score"] for r in rows),
               "completeness_score_mean": mean("completeness_score"), "graph_s_mean": mean("graph_s"),
               "n_active_features_mean": mean("n_active_features"),
               "peak_gpu_mem_gib_max": max(r["peak_gpu_mem_gib"] for r in rows)}
    if "bos_error_share" in rows[0]:
        summary.update({"bos_error_share_mean": mean("bos_error_share"),
                        "replacement_score_bos_zeroed_mean": mean("replacement_score_bos_zeroed"),
                        "replacement_score_bos_zeroed_median": statistics.median(
                            r["replacement_score_bos_zeroed"] for r in rows),
                        "completeness_score_bos_zeroed_mean": mean("completeness_score_bos_zeroed")})
    for field in ("part", "category", "length_bucket"):
        groups: dict[str, list[dict]] = {}
        for r in rows:
            if r.get(field) is not None:
                groups.setdefault(str(r[field]), []).append(r)
        if groups:
            summary[f"by_{field}"] = {
                g: {"n": len(rs), "replacement_score_mean": statistics.mean(r["replacement_score"] for r in rs),
                    "completeness_score_mean": statistics.mean(r["completeness_score"] for r in rs)}
                for g, rs in sorted(groups.items())}
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if not k.startswith("by_")}, indent=2))
    return summary


class Splicer:
    """Builds each layer's CLT reconstruction of hook_mlp_out from the features of that layer and all
    earlier ones. Decoders are read one source layer at a time (they do not all fit on a 32 GB GPU)."""

    def __init__(self, model):
        self.model = model
        self.clt = model.transcoders
        self.L = model.cfg.n_layers

    def features(self, layer: int, x):
        return self.clt.encode_layer(x.to(self.clt.dtype), layer)

    def contributions(self, j: int, f, out):
        """Add source layer j's features f (batch, pos, d_t) to out[l] for every l >= j."""
        import torch

        idx = f.abs().sum((0, 1)).nonzero()[:, 0]
        if len(idx) == 0:
            return
        dec = self.clt._get_decoder_vectors(j, idx.cpu())  # (n_active, L - j, d_model)
        fa = f[..., idx]
        for k in range(self.L - j):
            c = torch.einsum("bpf,fd->bpd", fa, dec[:, k])
            out[j + k] = c if out[j + k] is None else out[j + k] + c

    def open_loop(self, xs: list):
        """Reconstructions of every layer from the given (true) inputs."""
        out = [None] * self.L
        for j in range(self.L):
            self.contributions(j, self.features(j, xs[j]), out)
        return [self.finish(l, out[l], xs[l]) for l in range(self.L)]

    def finish(self, l: int, r, x):
        import torch

        b = self.clt.b_dec[l]
        r = (torch.zeros(*x.shape[:-1], b.shape[-1], device=x.device, dtype=b.dtype) if r is None else r) + b
        if self.clt.W_skip is not None:
            r = r + x.to(self.clt.dtype) @ self.clt.W_skip[l]
        return r

    def closed_loop_hooks(self):
        """Hooks that replace every layer's MLP output with its reconstruction inside the run."""
        state = {"out": [None] * self.L, "x": {}}

        def on_in(x, hook, l):
            state["x"][l] = x
            self.contributions(l, self.features(l, x), state["out"])

        def on_out(y, hook, l):
            r = self.finish(l, state["out"][l], state["x"][l])
            if l == self.L - 1:
                state["out"] = [None] * self.L
            return r.to(y.dtype)

        hooks = []
        for l in range(self.L):
            hooks.append((f"blocks.{l}.{self.clt.feature_input_hook}", lambda x, hook, l=l: on_in(x, hook, l)))
            hooks.append((f"blocks.{l}.hook_mlp_out", lambda y, hook, l=l: on_out(y, hook, l)))
        return hooks


def stats(args) -> None:
    import torch
    import torch.nn.functional as F
    from recon_ev import val_batches

    model = load(args.clt, torch.bfloat16, args.own_layer)
    L = model.cfg.n_layers
    sp = Splicer(model)
    bos = model.tokenizer.bos_token_id
    inp = model.transcoders.feature_input_hook

    def loss(tokens, hooks, clean_lp):
        """Next-token loss, KL(clean || spliced) and top-1 agreement with the clean run, over non-BOS targets."""
        logits = model.run_with_hooks(tokens, fwd_hooks=hooks)
        lp = F.log_softmax(logits[:, :-1].float(), -1)
        del logits
        tgt = tokens[:, 1:]
        keep = tgt.ne(bos).float()
        n = keep.sum()
        ce = float(-(lp.gather(-1, tgt[..., None])[..., 0] * keep).sum() / n)
        kl = float(((clean_lp.exp() * (clean_lp - lp)).sum(-1) * keep).sum() / n)
        top1 = float((lp.argmax(-1).eq(clean_lp.argmax(-1)).float() * keep).sum() / n)
        return ce, kl, top1

    tokens = val_batches(model.tokenizer, args.n_ctx, args.ctx)
    clean, spliced, single = [], [], [[] for _ in range(L)]
    kl_all, top1_all, kl_one, top1_one = [], [], [[] for _ in range(L)], [[] for _ in range(L)]
    with torch.no_grad():
        for i in range(0, len(tokens), args.batch):
            t = tokens[i : i + args.batch].cuda()
            cache: dict[str, torch.Tensor] = {}
            names = [f"blocks.{l}.{inp}" for l in range(L)]
            logits = model.run_with_hooks(t, fwd_hooks=[(n, lambda x, hook: cache.__setitem__(hook.name, x)) for n in names])
            lp = F.log_softmax(logits[:, :-1].float(), -1)
            keep = t[:, 1:].ne(bos)
            clean.append(float(-(lp.gather(-1, t[:, 1:, None])[..., 0] * keep).sum() / keep.sum()))
            del logits
            recon = sp.open_loop([cache[n] for n in names])
            del cache
            for l in range(L):
                ce, kl, top1 = loss(t, [(f"blocks.{l}.hook_mlp_out", lambda y, hook, r=recon[l]: r.to(y.dtype))], lp)
                single[l].append(ce)
                kl_one[l].append(kl)
                top1_one[l].append(top1)
            del recon
            ce, kl, top1 = loss(t, sp.closed_loop_hooks(), lp)
            spliced.append(ce)
            kl_all.append(kl)
            top1_all.append(top1)
            del lp
            print(f"[stats] batch {i // args.batch + 1}: clean {clean[-1]:.3f} all-layers {spliced[-1]:.3f}", flush=True)
    mean = lambda v: sum(v) / len(v)  # noqa: E731
    ce = {"clean": mean(clean), "all_layers": mean(spliced), "single_layer": [mean(v) for v in single]}
    ce["increase_all_layers"] = ce["all_layers"] - ce["clean"]
    ce["increase_single_layer_mean"] = mean(ce["single_layer"]) - ce["clean"]
    print(f"[stats] loss clean {ce['clean']:.3f}, all layers replaced {ce['all_layers']:.3f} "
          f"(+{ce['increase_all_layers']:.3f}), one layer at a time +{ce['increase_single_layer_mean']:.3f}", flush=True)
    sub = {"kl_all_layers": mean(kl_all), "top1_all_layers": mean(top1_all),
           "kl_single_layer": [mean(v) for v in kl_one], "top1_single_layer": [mean(v) for v in top1_one]}
    sub["kl_single_layer_mean"] = mean(sub["kl_single_layer"])
    sub["top1_single_layer_mean"] = mean(sub["top1_single_layer"])
    print(f"[stats] KL all layers {sub['kl_all_layers']:.3f}, top-1 {sub['top1_all_layers']:.3f}; one layer "
          f"KL {sub['kl_single_layer_mean']:.4f}, top-1 {sub['top1_single_layer_mean']:.3f}", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    if args.loss_only:
        (args.out / "summary.json").write_text(json.dumps(
            {"replacement": f"clt-reference:{args.clt}", "loss": ce, "substitution": sub}, indent=2))
        return

    prompts, _ = read_prompts(args.prompts, args.limit)
    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for p in prompts:
        toks = model.to_tokens(p["prompt"])
        cache = {}
        deltas = [torch.zeros(1, toks.shape[1], model.cfg.d_model, device="cuda", dtype=torch.bfloat16,
                              requires_grad=True) for _ in range(L)]
        hooks = []
        for l in range(L):
            hooks.append((f"blocks.{l}.{inp}", lambda x, hook: cache.__setitem__(hook.name, x.detach())))
            hooks.append((f"blocks.{l}.hook_mlp_out",
                          lambda y, hook, l=l: (cache.__setitem__(hook.name, y.detach()), y + deltas[l])[1]))
        final: dict = {}
        hooks.append(("ln_final.hook_normalized", lambda x, hook: final.__setitem__("x", x)))
        logits = model.run_with_hooks(toks, fwd_hooks=hooks)
        target = int(logits[0, -1].argmax())
        (final["x"][0, -1].float() @ model.W_U[:, target].float()).backward()
        e_n = y_n = e_g = y_g = 0.0
        per_layer = []
        with torch.no_grad():
            recon = sp.open_loop([cache[f"blocks.{l}.{inp}"] for l in range(L)])
            for l in range(L):
                y = cache[f"blocks.{l}.hook_mlp_out"][0, 1:].float()
                g = deltas[l].grad[0, 1:].float()
                e = y - recon[l][0, 1:].float()
                a, b = float((e * g).sum(-1).abs().sum()), float((y * g).sum(-1).abs().sum())
                e_n += float(e.norm(dim=-1).sum())
                y_n += float(y.norm(dim=-1).sum())
                e_g += a
                y_g += b
                per_layer.append(a / max(b, 1e-12))
        rows.append({"id": p.get("id"), "part": p.get("part"), "category": p.get("category"),
                     "length_bucket": p.get("length_bucket"), "err_norm": e_n / y_n, "err_logit": e_g / y_g,
                     "err_logit_by_layer": per_layer})
    with (args.out / "error_stats.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    summary = {"replacement": f"clt-reference:{args.clt}", "loss": ce, "substitution": sub, "n_prompts": len(rows),
               "err_norm": mean([r["err_norm"] for r in rows]), "err_logit": mean([r["err_logit"] for r in rows])}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(f"[stats] {len(rows)} prompts: err_norm {summary['err_norm']:.3f}, err_logit {summary['err_logit']:.3f}",
          flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["score", "stats"])
    ap.add_argument("--clt", default=DEFAULT_CLT)
    ap.add_argument("--prompts", type=Path, default=HERE / "prompts.json")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--max-feature-nodes", type=int, default=10000)
    ap.add_argument("--max-n-logits", type=int, default=10)
    ap.add_argument("--desired-logit-prob", type=float, default=0.95)
    ap.add_argument("--batch-size", type=int, default=128)
    ap.add_argument("--own-layer", action="store_true",
                    help="count a CLT's writes into later layers as error (see own_layer_only)")
    ap.add_argument("--keep-bos", action="store_true", help="score: keep BOS features and error, as run_eval.py does")
    ap.add_argument("--n-ctx", type=int, default=32, help="stats: val windows for the loss")
    ap.add_argument("--loss-only", action="store_true", help="stats: loss, KL and top-1 only (no per-prompt sizes)")
    ap.add_argument("--ctx", type=int, default=1024)
    ap.add_argument("--batch", type=int, default=4)
    args = ap.parse_args()
    score(args) if args.mode == "score" else stats(args)


if __name__ == "__main__":
    main()
