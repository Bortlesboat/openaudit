#!/usr/bin/env python
"""Convert our cross-layer transcoder (train_clt.py, llamascopium format) to circuit-tracer's CLT
format, so that eval/clt_reference.py can score it with circuit-tracer's attribution.

llamascopium's CLT gates TopK (per layer, after a ReLU) on hidden_pre * ||W_D||, the norm of each
feature's decoders to all later layers, and divides by it again. The decoder norm is folded into the
encoder and its inverse into the decoders, which gives the same features with a plain ReLU + TopK;
circuit-tracer has no TopK CLT, so meta.json carries top_k and clt_reference.py installs it.

Training normalizes each layer's input and output by a dataset-wise norm, and train_clt.py's final
save folds those scales into the weights (save_pretrained(fold_activation_scale=True)). Folding
scales each decoder W_D[to][from] by in(from)/out(to), a different factor per target layer, so the
decoder norms after folding rank features differently from the ones used in training. The gate here
uses the training decoder norms (the folding undone), so the converted CLT selects the same features
as the trained model; the check compares it with a forward pass as in training.

  .venv/bin/python eval/clt_to_circuit_tracer.py runs/clt-200M runs/ct-format/clt-200M
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import torch
from safetensors.torch import load_file, save_file


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clt", type=Path, help="folder with config.json + sae_weights.safetensors (train_clt.py, or merge_clt_ranks.py)")
    ap.add_argument("out", type=Path)
    ap.add_argument("--unfolded", action="store_true",
                    help="the weights are as in training (dataset norms not folded in), e.g. a snapshot")
    ap.add_argument("--check", type=int, default=256, help="random inputs for the check against training")
    args = ap.parse_args()
    # Read lazily, one decoder at a time: the float32 weights are about the size of a machine's RAM.
    from types import SimpleNamespace

    from safetensors import safe_open

    c = json.loads((args.clt / "config.json").read_text())
    cfg = SimpleNamespace(**c, d_sae=round(c["d_model"] * c["expansion_factor"]))
    assert cfg.act_fn == "topk", cfg.act_fn
    L = len(cfg.hook_points_in)
    f = safe_open(str(args.clt / "sae_weights.safetensors"), "pt")
    norms = {k.split(".", 1)[1]: float(f.get_tensor(k)) for k in f.keys()
             if k.startswith("dataset_average_activation_norm.")}
    assert norms, "no dataset norms saved with the weights"
    fin = torch.tensor([math.sqrt(cfg.d_model) / norms[h] for h in cfg.hook_points_in])  # x_train = x * fin
    fout = torch.tensor([math.sqrt(cfg.d_model) / norms[h] for h in cfg.hook_points_out])  # y = y_train / fout
    with torch.no_grad():
        # Inference (folded) weights: raw activations in and out. Unfolded weights are folded on reading.
        get = lambda k: f.get_tensor(k).float()  # noqa: E731
        W_E = get("W_E")
        b_Ef, b_Df = get("b_E"), torch.stack([get(f"b_D.{j}") for j in range(L)])
        if args.unfolded:
            b_Ef /= fin[:, None]
            b_Df /= fout[:, None]

        def fold(j, i=None):  # inference W_D[j] (decoders into layer j), or its part from layer i
            if i is None:
                w = get(f"W_D.{j}")
                return w * (fin[: j + 1] / fout[j])[:, None, None] if args.unfolded else w
            w = f.get_slice(f"W_D.{j}")[i].float()
            return w * float(fin[i] / fout[j]) if args.unfolded else w

        class Lazy:
            def __getitem__(self, j):
                return fold(j)

        W_Df = Lazy()
        b_Et = b_Ef * fin[:, None]
        if cfg.sparsity_include_decoder_norm:
            # Training decoder norms: W_D[j][i] in training is W_Df[j][i] * fout[j] / fin[i].
            sq = torch.zeros(L, cfg.d_sae)
            sq_f = torch.zeros(L, cfg.d_sae)
            for j in range(L):
                wj = W_Df[j]
                for i in range(j + 1):
                    nn2 = wj[i].pow(2).sum(-1)
                    sq[i] += nn2 * float(fout[j] / fin[i]) ** 2
                    sq_f[i] += nn2
            dn, dn_folded = sq.sqrt(), sq_f.sqrt()
        else:
            dn = dn_folded = torch.ones_like(b_Ef)
        enc = []
        args.out.mkdir(parents=True, exist_ok=True)
        for i in range(L):
            e = {f"W_enc_{i}": (W_E[i] * dn[i]).T.contiguous(), f"b_enc_{i}": (b_Ef[i] * dn[i]).contiguous(),
                 f"b_dec_{i}": b_Df[i].contiguous()}
            d = {f"W_dec_{i}": (torch.stack([fold(j, i) for j in range(i, L)], 1) / dn[i][:, None, None]).contiguous()}
            save_file(e, str(args.out / f"W_enc_{i}.safetensors"))
            save_file(d, str(args.out / f"W_dec_{i}.safetensors"))
            enc.append(e)
            del d  # decoders are read back one layer at a time for the check (about the model's size)
            print(f"[convert] layer {i}", flush=True)

        # Check against training's forward pass, written out from llamascopium's CLT.encode/decode:
        # normalized input, TopK on hidden_pre * training decoder norm, normalized output.
        x = torch.randn(args.check, L, cfg.d_model) / fin[None, :, None]  # about the dataset norm
        xt = x * fin[None, :, None]
        ht = torch.einsum("bld,lds->bls", xt, W_E) + b_Et
        g = ht * dn
        g = g * g.gt(0)
        _, it = g.topk(cfg.top_k, dim=-1)
        at = torch.zeros_like(g).scatter_(-1, it, g.gather(-1, it)) / dn
        # Training output / fout[j] = sum_i (at_i / fin[i]) W_Df[j][i] + b_Df[j].
        af = at / fin[None, :, None]
        ref = torch.stack([torch.einsum("bis,isd->bd", af[:, : j + 1], W_Df[j]) + b_Df[j] for j in range(L)], 1)
        rec = torch.stack([b_Df[j].expand(args.check, -1).clone() for j in range(L)], 1)
        same, same_folded = [], []
        agree = torch.ones(args.check, dtype=torch.bool)  # inputs with the same active features on every layer
        for i in range(L):
            pre = x[:, i] @ enc[i][f"W_enc_{i}"].T + enc[i][f"b_enc_{i}"]
            pre = pre * pre.gt(0)
            _, idx = pre.topk(cfg.top_k, dim=-1)
            a = torch.zeros_like(pre).scatter_(-1, idx, pre.gather(-1, idx))
            rec[:, i:] += torch.einsum("bf,fkd->bkd", a, load_file(str(args.out / f"W_dec_{i}.safetensors"))[f"W_dec_{i}"])
            on_t = at[:, i].gt(0)
            eq = (a.gt(0) == on_t).all(-1)
            agree &= eq
            same.append(float(eq.float().mean()))
            # What the folded decoder norms would select (for the record).
            hf = x[:, i] @ W_E[i] + b_Ef[i]
            gf = hf * dn_folded[i]
            gf = gf * gf.gt(0)
            _, idf = gf.topk(cfg.top_k, dim=-1)
            onf = torch.zeros_like(gf, dtype=torch.bool).scatter_(-1, idf, gf.gather(-1, idf).gt(0))
            same_folded.append(float(((onf & on_t).sum(-1).float() / on_t.sum(-1).clamp(min=1)).mean()))
        # (A feature at the TopK boundary can flip on rounding; such an input differs in every later layer.)
        err = [float((rec[agree, j] - ref[agree, j]).norm() / ref[agree, j].norm()) for j in range(L)]
    hook = lambda h: h.split(".", 2)[2]  # noqa: E731
    (args.out / "meta.json").write_text(json.dumps({
        "clt": True, "source": str(args.clt), "n_layers": L, "d_sae": cfg.d_sae, "top_k": cfg.top_k,
        "feature_input_hook": hook(cfg.hook_points_in[0]), "feature_output_hook": hook(cfg.hook_points_out[0]),
        "unfolded_source": args.unfolded, "worst_rel_diff": max(err), "min_same_active_set": min(same),
        "folded_norm_overlap_by_layer": same_folded}, indent=2))
    print(f"[convert] {L} layers, d_sae {cfg.d_sae}, k {cfg.top_k}; vs training forward: worst rel diff "
          f"{max(err):.2e}, same active set on {min(same):.3f} of inputs (worst layer); folded decoder norms "
          f"would keep {min(same_folded):.3f}-{max(same_folded):.3f} of the active features")
    assert max(err) < 1e-3 and min(same) > 0.99, (err, same)


if __name__ == "__main__":
    main()
