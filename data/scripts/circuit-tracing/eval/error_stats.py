#!/usr/bin/env python
"""How much the model's predictions lose with each MLP replacement, and how big its errors are in
the directions the prediction reads.

1. Next-token loss on held-out Pile text (the val file of monology/pile-uncopyrighted): the model's
   own loss, the loss with every layer's MLP output replaced by its reconstruction at once (no
   error terms), and the mean over layers of the loss with that one layer replaced. For the same
   splices, the substitution quality: KL(clean || spliced) of the next-token distribution, and
   top-1 agreement (the spliced model's top prediction equals the clean model's), per token.
2. For each prompt of a prompt set, with the model's top prediction as the target: at every layer
   and position, the error e = y - y_hat (y: true MLP output, from the true input, as in the
   graph's error nodes) and g, the gradient of the target logit (before the final softcap) with
   respect to that MLP output.
     err_norm  = sum ||e|| / sum ||y||               (error size, all directions)
     err_logit = sum |e . g| / sum |y . g|           (error size along what the target logit reads)

  .venv/bin/python eval/error_stats.py --replacement neurons --prompts runs/prompts-hybrid.json --out runs/stats/neurons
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
    ap.add_argument("--replacement", required=True, help="MLP replacement spec, or none (with --attn)")
    ap.add_argument("--attn", help="Attention replacement spec (e.g. transcoders:<lorsa run>), spliced in at every "
                    "layer of every substitution; loaded in bfloat16")
    ap.add_argument("--prompts", type=Path, required=True)
    ap.add_argument("--top-k", type=int, default=64)
    ap.add_argument("--n-ctx", type=int, default=32, help="Val windows for the loss")
    ap.add_argument("--ctx", type=int, default=1024)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--data", choices=["pile", "fineweb"], default="pile", help="Text for the loss (see recon_ev)")
    ap.add_argument("--no-single", action="store_true", help="Skip the one-layer-at-a-time substitutions")
    ap.add_argument("--loss-only", action="store_true", help="Skip the per-prompt error sizes (part 2)")
    args = ap.parse_args()
    # Substitution splices the reconstruction into the model, whose post-norm then scales it by its own
    # size: neurons take the norm's scale from the reconstruction here (set before neurons is imported).
    os.environ.setdefault("NEURON_POST_SCALE", "recon")

    import torch
    import torch.nn.functional as F

    from llamascopium import LanguageModelConfig, load_model
    from recon_ev import val_batches
    from run_eval import load_replacement

    model = load_model(LanguageModelConfig(model_name="google/gemma-2-2b", device="cuda", dtype=torch.bfloat16,
                                           backend="transformer_lens"))
    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    L = model.cfg.n_layers
    mods = [] if args.replacement == "none" else load_replacement(args.replacement, model, args.top_k, "half", "cuda",
                                                                   torch.float32)
    assert len(mods) in (0, L)
    attn = load_replacement(args.attn, model, args.top_k, "half", "cuda", torch.bfloat16) if args.attn else []
    assert len(attn) in (0, L) and (mods or attn), "nothing to substitute"
    attn = sorted(attn, key=lambda m: int(m.cfg.hook_point_out.split(".")[1]))
    assert all(m.cfg.hook_point_out == f"blocks.{l}.hook_attn_out" for l, m in enumerate(attn))

    def attn_hooks(layers):
        stash: dict[int, torch.Tensor] = {}
        hooks = []
        for l in layers:
            m = attn[l]
            hooks.append((f"blocks.{l}.ln1.hook_normalized", lambda x, hook, l=l: stash.__setitem__(l, x)))
            hooks.append((f"blocks.{l}.hook_attn_out",
                          lambda y, hook, l=l, m=m: m.decode(m.encode(stash[l].to(torch.bfloat16))).to(y.dtype)))
        return hooks

    def recon(l: int, x: torch.Tensor) -> torch.Tensor:
        m = mods[l]
        return m.decode(m.encode(x.float())).to(x.dtype)

    def splice_hooks(layers, all_attn=False):
        """MLP splices at layers; with --attn, attention splices at every layer when all_attn, else at the same
        layers if there is no MLP replacement."""
        a = attn_hooks(range(L)) if attn and all_attn else attn_hooks(layers) if attn and not mods else []
        return a + mlp_hooks(layers) if mods else a

    def mlp_hooks(layers):
        if hasattr(mods[0], "shared"):  # a CLT: every layer up to the last replaced one encodes, as its decoders sum them
            hooks = [(f"blocks.{l}.ln2.hook_normalized", lambda x, hook, l=l: (mods[l].encode(x.float()), x)[1])
                     for l in range(max(layers) + 1)]
            hooks += [(f"blocks.{l}.hook_mlp_out", lambda y, hook, l=l: mods[l].decode(mods[l].shared.acts[l]).to(y.dtype))
                      for l in layers]
            return hooks
        stash: dict[int, torch.Tensor] = {}
        hooks = []
        for l in layers:
            hooks.append((f"blocks.{l}.ln2.hook_normalized", lambda x, hook, l=l: stash.__setitem__(l, x)))
            hooks.append((f"blocks.{l}.hook_mlp_out", lambda y, hook, l=l: recon(l, stash[l])))
        return hooks

    def loss(tokens, hooks, clean_logits=None, chunk=128):
        """Loss, and with clean_logits (the clean model's logits) also KL(clean || this) and top-1
        agreement with the clean model, over positions whose next token is not BOS. Log-softmax runs in
        chunks of positions, so the full-vocabulary float32 tensors never exist at once."""
        logits = model.run_with_hooks(tokens, fwd_hooks=hooks)[:, :-1]
        tgt = tokens[:, 1:]
        keep = tgt.ne(model.tokenizer.bos_token_id)
        n = float(keep.sum())
        ce = kl = top1 = 0.0
        for i in range(0, logits.shape[1], chunk):
            sl = slice(i, i + chunk)
            lp = F.log_softmax(logits[:, sl].float(), -1)
            k = keep[:, sl]
            ce += float(-(lp.gather(-1, tgt[:, sl, None])[..., 0] * k).sum())
            if clean_logits is not None:
                clp = F.log_softmax(clean_logits[:, sl].float(), -1)
                kl += float(((clp.exp() * (clp - lp)).sum(-1) * k).sum())
                top1 += float((lp.argmax(-1).eq(clp.argmax(-1)) & k).sum())
                del clp
            del lp
        if clean_logits is None:
            return ce / n, logits
        return ce / n, kl / n, top1 / n

    # 1. Next-token loss.
    tokens = val_batches(model.tokenizer, args.n_ctx, args.ctx, args.data)
    clean, spliced, single = [], [], [[] for _ in range(0 if args.no_single else L)]
    with torch.no_grad():
        for i in range(0, len(tokens), args.batch):
            t = tokens[i : i + args.batch].cuda()
            c, clean_logits = loss(t, [])
            clean.append(c)
            spliced.append(loss(t, splice_hooks(range(L), all_attn=True), clean_logits))
            for l in ([] if args.no_single else range(L)):
                single[l].append(loss(t, splice_hooks([l]), clean_logits))
            del clean_logits
    mean = lambda v: sum(v) / len(v)  # noqa: E731
    col = lambda v, j: mean([x[j] for x in v])  # noqa: E731
    sub = {"kl_all_layers": col(spliced, 1), "top1_all_layers": col(spliced, 2),
           "kl_single_layer": [col(v, 1) for v in single], "top1_single_layer": [col(v, 2) for v in single]}
    # Per batch (per window with --batch 1), for error bars.
    sub["kl_all_layers_per_batch"] = [x[1] for x in spliced]
    sub["top1_all_layers_per_batch"] = [x[2] for x in spliced]
    if args.no_single:
        sub["kl_single_layer"] = sub["top1_single_layer"] = []
        single = []
    sub["kl_single_layer_mean"] = mean(sub["kl_single_layer"]) if single else float("nan")
    sub["top1_single_layer_mean"] = mean(sub["top1_single_layer"]) if single else float("nan")
    spliced = [x[0] for x in spliced]
    single = [[x[0] for x in v] for v in single]
    ce = {"clean": mean(clean), "all_layers": mean(spliced), "single_layer": [mean(v) for v in single]}
    ce["increase_all_layers"] = ce["all_layers"] - ce["clean"]
    ce["increase_single_layer_mean"] = mean(ce["single_layer"]) - ce["clean"] if single else float("nan")
    print(f"[stats] loss clean {ce['clean']:.3f}, all layers replaced {ce['all_layers']:.3f} "
          f"(+{ce['increase_all_layers']:.3f}), one layer at a time +{ce['increase_single_layer_mean']:.3f}", flush=True)
    print(f"[stats] KL all layers {sub['kl_all_layers']:.3f}, top-1 {sub['top1_all_layers']:.3f}; one layer at a time "
          f"KL {sub['kl_single_layer_mean']:.4f}, top-1 {sub['top1_single_layer_mean']:.3f}", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    if args.loss_only:
        (args.out / "summary.json").write_text(json.dumps({"replacement": args.replacement, "loss": ce,
                                                           "substitution": sub}, indent=2))
        return

    # 2. Per-prompt error size, overall and along the target logit's gradient.
    prompts = [p if isinstance(p, dict) else {"prompt": p} for p in json.loads(args.prompts.read_text())["prompts"]]
    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for p in prompts:
        toks = model.to_tokens(p["prompt"])
        cache: dict[str, torch.Tensor] = {}
        deltas = [torch.zeros(1, toks.shape[1], model.cfg.d_model, device="cuda", dtype=torch.bfloat16,
                              requires_grad=True) for _ in range(L)]
        hooks = []
        for l in range(L):
            hooks.append((f"blocks.{l}.ln2.hook_normalized", lambda x, hook: cache.__setitem__(hook.name, x.detach())))
            hooks.append((f"blocks.{l}.hook_mlp_out",
                          lambda y, hook, l=l: (cache.__setitem__(hook.name, y.detach()), y + deltas[l])[1]))
        final: dict[str, torch.Tensor] = {}
        hooks.append(("ln_final.hook_normalized", lambda x, hook: final.__setitem__("x", x)))
        logits = model.run_with_hooks(toks, fwd_hooks=hooks)
        target = int(logits[0, -1].argmax())
        # The target logit before Gemma's final softcap: for confident predictions the softcap
        # saturates and its gradient underflows in bf16.
        (final["x"][0, -1].float() @ model.W_U[:, target].float()).backward()
        e_n = y_n = e_g = y_g = 0.0
        per_layer = []
        with torch.no_grad():
            for l in range(L):
                x = cache[f"blocks.{l}.ln2.hook_normalized"][0, 1:]
                y = cache[f"blocks.{l}.hook_mlp_out"][0, 1:].float()
                g = deltas[l].grad[0, 1:].float()
                e = y - recon(l, x).float()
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
    summary = {"replacement": args.replacement, "loss": ce, "substitution": sub, "n_prompts": len(rows),
               "err_norm": mean([r["err_norm"] for r in rows]), "err_logit": mean([r["err_logit"] for r in rows])}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(f"[stats] {len(rows)} prompts: err_norm {summary['err_norm']:.3f}, err_logit {summary['err_logit']:.3f}",
          flush=True)


if __name__ == "__main__":
    main()
