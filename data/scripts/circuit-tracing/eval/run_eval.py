#!/usr/bin/env python
"""Build an attribution graph for each prompt with one replacement and score it.

Graphs come from the vendored llamascopium's attribution (the path Neuronpedia's CRM graph server
uses), with the same settings for every replacement: up to --max-feature-nodes features, target
logits = the top logits covering 95% of probability (at most 10), and no pruning: scores are
computed on the full graph (eval/scores.py).

Each graph is scored two ways: with the features and errors at BOS as nodes like any other (the
plain fields), and with them as constants, as circuit-tracer does (the *_bos_zeroed fields). Our
transcoders are not trained on BOS, so with BOS kept its error counts against them. bos_error_share
is the share of the influence that starts at BOS error nodes, with BOS kept.

Replacements:
  neurons                  sparsified MLP neurons (eval/neurons.py), TopK --top-k per layer
  neurons:<dir>            the same, with the linear correction fit by eval/fit_neuron_correction.py
  neurons@<b>              neurons with a fraction b of each error moved into a constant: a test of
                           how the scores respond to error size (see neurons.py, `blend`)
  skip:<run dir>           skip transcoders trained by train.py (kind: skip_plt)
  attnerr                  attention as error: no features, error = the whole attention output
                           (eval/null_attention.py); e.g. transcoders:<run>+attnerr
  A+B                      several at once, e.g. transcoders:runs/plt+transcoders:runs/lorsa (Lorsa
                           runs load like transcoders)
  transcoders:<run dir>    per-layer transcoders trained by train.py (layer_XX/ folders)

  .venv/bin/python eval/run_eval.py --replacement neurons --out runs/eval/neurons-k64
Writes per-prompt rows to scores.jsonl and the means to summary.json.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
sys.path.insert(0, str(HERE))


def load_replacement(spec: str, model, top_k: int, grad_mode: str, device: str, dtype):
    if "+" in spec:  # several replacements at once, e.g. transcoders:<run>+transcoders:<lorsa run>
        return [m for part in spec.split("+") for m in load_replacement(part, model, top_k, grad_mode, device, dtype)]
    if spec == "attnerr":
        from null_attention import null_attention_modules

        return null_attention_modules(model)
    if spec == "mlpnode":  # the real model's MLPs as one node per layer and position (no error)
        from neurons import MLPNode

        return [MLPNode(model, layer, grad_mode=grad_mode) for layer in range(model.cfg.n_layers)]
    if spec.split("@")[0] == "neurons" or spec.startswith("neurons:"):
        from neurons import neuron_modules

        spec, _, blend = spec.partition("@")
        corr = spec.split(":", 1)[1] if ":" in spec else None
        return neuron_modules(model, top_k=top_k, grad_mode=grad_mode, correction_dir=corr, blend=float(blend or 0))
    if spec.startswith("skip:"):
        sys.path.insert(0, str(HERE.parent))
        from variants import SkipTranscoder

        run = Path(spec.split(":", 1)[1])
        return [SkipTranscoder.load(d, device=device, dtype=dtype) for d in sorted(run.glob("layer_*"))]
    if spec.startswith(("clt:", "clt-dense:")):  # a cross-layer transcoder in circuit-tracer format (clt_llamascopium.py)
        from clt_llamascopium import clt_modules

        return clt_modules(spec.split(":", 1)[1], device=device, dtype=dtype, dense=spec.startswith("clt-dense:"))
    if spec.startswith("transcoders:"):
        from llamascopium.models.sparse_dictionary import SparseDictionary

        run = Path(spec.split(":", 1)[1])
        return [
            SparseDictionary.from_pretrained(str(d), device=device, dtype=dtype)
            for d in sorted(run.glob("layer_*"))
        ]
    raise ValueError(f"unknown replacement {spec!r}")


class CapProbe:
    """Wraps llamascopium's greedy feature collection to see what the node cap leaves out.

    attribute() collects at most max_features of the active features, greedily by estimated
    influence on the logits, then keeps only edges between collected nodes, tokens and errors:
    edges from the features it left out are dropped (not added to the error nodes). Before they
    are dropped, we measure how much of each kept node's input came from left-out features,
    weighted like completeness (by influence on the logits).
    """

    def __init__(self):
        import llamascopium.circuits.attribution as att

        self.att = att
        self.orig = att.greedily_collect_attribution
        self.last: dict = {}
        att.greedily_collect_attribution = self.wrapped

    def wrapped(self, targets, sources, intermediates, max_intermediates, reduction_weight, max_iter=100, **kwargs):
        import torch

        n_active = len(intermediates.downstream.dimension)
        attribution, collected = self.orig(
            targets, sources, intermediates, min(max_intermediates, n_active), reduction_weight, max_iter, **kwargs
        )
        # Rows are targets then collected, in order (attribution.dimensions[0]). Never a float copy of
        # the whole matrix: for long prompts it is several GB.
        A = attribution.data
        kept_cols = attribution.dimensions[1].nodes_to_offsets(sources.dimension + collected)
        total = torch.cat([A[s : s + 1024].abs().sum(1, dtype=torch.float32) for s in range(0, len(A), 1024)])
        kept_abs = A[:, kept_cols].abs().float()
        dropped_share = (total - kept_abs.sum(1)).clamp(min=0) / total.clamp(min=1e-10)
        total = total.clamp(min=1e-10)
        # Weight rows by their influence on the logits in the kept graph (logits weighted by prob).
        n_t = len(targets.dimension)
        idx = attribution.dimensions[1].nodes_to_offsets(collected)
        inner = A[n_t:, idx].abs().float() / total[n_t:, None]  # collected <- collected, normalized by full input
        to_collected = A[:n_t, idx].abs().float() / total[:n_t, None]
        del kept_abs
        w = reduction_weight.float().to(A.device)
        cur = w @ to_collected
        infl = cur.clone()
        for _ in range(1000):
            cur = cur @ inner
            if not cur.any():
                break
            infl += cur
        weights = torch.cat([w, infl])
        self.last = {
            "n_active_features": n_active,
            "n_collected": len(collected),
            "dropped_input_share": float((dropped_share * weights).sum() / weights.sum()),
            "dropped_input_share_logits": float((dropped_share[:n_t] * w).sum() / w.sum()),
        }
        return attribution, collected


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--replacement", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--prompts", type=Path, default=HERE / "prompts.json")
    ap.add_argument("--limit", type=int, help="Only the first N prompts")
    ap.add_argument("--model", default="google/gemma-2-2b")
    ap.add_argument("--dtype", default="bfloat16", choices=["float32", "bfloat16"])
    ap.add_argument("--top-k", type=int, default=64, help="Neurons kept per layer and token (neurons only)")
    ap.add_argument("--grad-mode", default="half", choices=["half", "up", "gate"], help="Neurons only, see neurons.py")
    ap.add_argument("--max-feature-nodes", type=int, default=10000, help="0: all active features")
    ap.add_argument("--max-n-logits", type=int, default=10)
    ap.add_argument("--desired-logit-prob", type=float, default=0.95)
    ap.add_argument("--batch-size", type=int, default=16, help="Backward passes per batch in attribution")
    ap.add_argument("--update-interval", type=int, default=4,
                    help="Backward batches between re-rankings of the features to collect (1: every batch)")
    ap.add_argument("--save-graphs", action="store_true",
                    help="Also write each pruned graph in Neuronpedia's format to OUT/graphs/<id>.json.gz")
    ap.add_argument("--graph-scan", default="gemma-2-2b", help="Neuronpedia model id written in each graph")
    ap.add_argument("--graph-name", help="Slug prefix of the saved graphs. Default: the --out folder name")
    ap.add_argument("--graph-node-threshold", type=float, default=0.8, help="Saved graphs keep this share of node influence")
    ap.add_argument("--graph-edge-threshold", type=float, nargs="+", default=[0.8],
                    help="... and this share of edge influence (Neuronpedia's default is 0.98, about 5x larger "
                         "files). Several values write one file each, <id>.e<value>.json.gz")
    ap.add_argument("--graph-source-set", help="Neuronpedia source set of the features, so they link to dashboards")
    args = ap.parse_args()

    import torch

    from llamascopium import LanguageModelConfig, load_model
    from scores import scores_from_attribution

    dtype = getattr(torch, args.dtype)
    # A list of strings (placeholder set) or of dicts from make_prompts.py (prompt, part, category, ...).
    prompts = [p if isinstance(p, dict) else {"prompt": p} for p in json.loads(args.prompts.read_text())["prompts"]]
    prompts = prompts[: args.limit]
    args.out.mkdir(parents=True, exist_ok=True)
    if args.save_graphs:
        from graph_export import to_neuronpedia, write_graph

        (args.out / "graphs").mkdir(exist_ok=True)

    model = load_model(
        LanguageModelConfig(
            model_name=args.model, device="cuda", dtype=dtype, backend="transformer_lens", prepend_bos=True
        )
    )
    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    probe = CapProbe()
    modules = load_replacement(args.replacement, model, args.top_k, args.grad_mode, "cuda", dtype)

    settings = {k: v for k, v in vars(args).items() if k not in ("out", "prompts")}
    settings["neuron_post_scale"] = os.environ.get("NEURON_POST_SCALE", "true")
    settings["prompts"] = str(args.prompts)
    rows = []
    with (args.out / "scores.jsonl").open("w") as f:
        for i, meta in enumerate(prompts):
            prompt = meta["prompt"]
            torch.cuda.reset_peak_memory_stats()
            torch.cuda.synchronize()
            t0 = time.time()
            ar = model.attribute(
                inputs=prompt,
                replacement_modules=modules,
                max_n_logits=args.max_n_logits,
                desired_logit_prob=args.desired_logit_prob,
                batch_size=args.batch_size,
                max_features=args.max_feature_nodes or 10**9,
                update_interval=args.update_interval,
            )
            torch.cuda.synchronize()
            t_graph = time.time() - t0
            s = scores_from_attribution(ar)
            z = scores_from_attribution(ar, zero_bos=True)
            row = {
                **{k: meta[k] for k in ("id", "part", "category", "length_bucket") if k in meta},
                "prompt": prompt,
                "replacement_score": s.replacement,
                "completeness_score": s.completeness,
                "error_share": s.error_share,
                "error_share_by_node": s.error_share_detail,
                "bos_error_share": s.error_share_detail["bos"],
                # Depth profile with BOS as a constant (circuit-tracer's convention).
                "layer_influence_bos_zeroed": z.layer_influence,
                "layer_direct_bos_zeroed": z.layer_direct,
                "layer_total_bos_zeroed": z.layer_total,
                "replacement_score_bos_zeroed": z.replacement,
                "completeness_score_bos_zeroed": z.completeness,
                "error_share_bos_zeroed": z.error_share,
                "n_tokens": len(ar.prompt_token_ids),
                "n_feature_nodes": len(ar.attribution.dimensions[0]) - len(ar.probs),
                "top_logits": ar.logit_tokens,
                "top_probs": [round(float(p), 4) for p in ar.probs],
                "graph_s": round(t_graph, 2),
                "score_s": round(time.time() - t0 - t_graph, 2),
                "peak_gpu_mem_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
            }
            row.update(probe.last)
            if args.save_graphs:
                gid = meta.get("id", f"p{i:04d}")
                many = len(args.graph_edge_threshold) > 1
                for edge in args.graph_edge_threshold:
                    t1 = time.time()
                    doc = to_neuronpedia(
                        ar,
                        slug=f"{args.graph_name or args.out.name}-{gid}",
                        scan=args.graph_scan,
                        prompt=prompt,
                        n_layers=model.cfg.n_layers,
                        replacement=args.replacement,
                        node_threshold=args.graph_node_threshold,
                        edge_threshold=edge,
                        source_set=args.graph_source_set,
                        generation_settings={k: settings[k] for k in (
                            "max_n_logits", "desired_logit_prob", "batch_size", "max_feature_nodes")},
                    )
                    sfx = f".e{edge}" if many else ""
                    row[f"graph_bytes{sfx}"] = write_graph(doc, args.out / "graphs" / f"{gid}{sfx}.json.gz")
                    row["graph_nodes"], row[f"graph_links{sfx}"] = len(doc["nodes"]), len(doc["links"])
                    row[f"export_s{sfx}"] = round(time.time() - t1, 2)
            rows.append(row)
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(f"[eval] {i + 1}/{len(prompts)} replacement {s.replacement:.3f} completeness {s.completeness:.3f} "
                  f"({t_graph:.1f}s, {row['peak_gpu_mem_gib']} GiB) {prompt[:50]!r}", flush=True)
            del ar

    def mean(key: str) -> float:
        return statistics.mean(r[key] for r in rows)

    summary = {
        "replacement": args.replacement,
        "settings": settings,
        "gpu": torch.cuda.get_device_name(0),
        "n_prompts": len(rows),
        "replacement_score_mean": mean("replacement_score"),
        "dropped_input_share_mean": mean("dropped_input_share"),
        "replacement_score_median": statistics.median(r["replacement_score"] for r in rows),
        "completeness_score_mean": mean("completeness_score"),
        "bos_error_share_mean": mean("bos_error_share"),
        "replacement_score_bos_zeroed_mean": mean("replacement_score_bos_zeroed"),
        "replacement_score_bos_zeroed_median": statistics.median(r["replacement_score_bos_zeroed"] for r in rows),
        "completeness_score_bos_zeroed_mean": mean("completeness_score_bos_zeroed"),
        "graph_s_mean": mean("graph_s"),
        "peak_gpu_mem_gib_max": max(r["peak_gpu_mem_gib"] for r in rows),
    }
    # Means per part (task / natural), task category and length bucket.
    for field in ("part", "category", "length_bucket"):
        groups: dict[str, list[dict]] = {}
        for r in rows:
            if field in r:
                groups.setdefault(str(r[field]), []).append(r)
        if groups:
            summary[f"by_{field}"] = {
                g: {
                    "n": len(rs),
                    "replacement_score_mean": statistics.mean(r["replacement_score"] for r in rs),
                    "completeness_score_mean": statistics.mean(r["completeness_score"] for r in rs),
                    "dropped_input_share_mean": statistics.mean(r["dropped_input_share"] for r in rs),
                    "replacement_score_bos_zeroed_mean": statistics.mean(
                        r["replacement_score_bos_zeroed"] for r in rs
                    ),
                    "completeness_score_bos_zeroed_mean": statistics.mean(
                        r["completeness_score_bos_zeroed"] for r in rs
                    ),
                }
                for g, rs in sorted(groups.items())
            }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
