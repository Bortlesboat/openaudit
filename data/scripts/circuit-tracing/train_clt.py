#!/usr/bin/env python
"""Train a cross-layer transcoder (CLT) with the same data, hooks and settings as train.py.

A CLT has one encoder per layer (reading that layer's MLP input) and a decoder from each layer to
every later layer's MLP output, so it is one model over all layers rather than a model per layer.
At full size (16k features per layer on 26 layers) its weights, gradients and Adam state are about
210 GB, so it is split across GPUs: run with torchrun, one process per GPU. The features are split
across the processes (llamascopium's "model" mesh dimension). Rank 0 runs Gemma and the data
stream of train.py and sends each batch to the other ranks.

  .venv/bin/python train_clt.py --config configs/clt-topk-gemma-2-2b.yaml --dry-run
  .venv/bin/torchrun --nproc-per-node 8 train_clt.py --config configs/clt-topk-gemma-2-2b.yaml \\
      --tokens 10000000 --no-save --out runs/clt-pilot

Writes metrics.jsonl and summary.json like train.py, and the CLT (unless --no-save). Every
checkpoint_every_tokens, each process writes its part of the weights and optimizer state to
resume/rank<r>.pt (for --resume), and at snapshot_tokens its part of the weights alone to
snap-<N>M/rank<r>.pt. On several GPUs the final weights are written the same way, as each process's
part in float32 and as in training (dataset norms not folded in), to final/rank<r>.pt; merge them with
merge_clt_ranks.py.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import platform
import time
from pathlib import Path

import train as T

HERE = Path(__file__).resolve().parent


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="Tiny run (2 layers, 200k tokens) to test the pipeline")
    ap.add_argument("--layers", type=lambda s: [int(x) for x in s.split(",")])
    ap.add_argument("--tokens", type=int, dest="total_training_tokens")
    ap.add_argument("--d-sae", type=int, dest="d_sae")
    ap.add_argument("--no-save", action="store_true", help="Do not write the weights (speed and memory pilots)")
    ap.add_argument("--resume", action="store_true", help="Continue from --out/resume/, if there is one")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    args = ap.parse_args()

    import torch
    import torch.distributed as dist
    import yaml

    cfg = T.load_config(args.config, args.dry_run, {"layers": args.layers, "total_training_tokens": args.total_training_tokens,
                                                    "d_sae": args.d_sae, "top_k": None})
    for kv in args.set:
        key, _, value = kv.partition("=")
        *path, last = key.split(".")
        node = cfg
        for part in path:
            node = node.setdefault(part, {})
        node[last] = yaml.safe_load(value)

    world = int(os.environ.get("WORLD_SIZE", "1"))
    rank = int(os.environ.get("RANK", "0"))
    torch.cuda.set_device(int(os.environ.get("LOCAL_RANK", "0")))
    mesh = None
    if world > 1:
        from torch.distributed.device_mesh import init_device_mesh

        # Long timeout: on --resume, rank 0 skips the data already used before the first collective.
        dist.init_process_group("nccl", timeout=datetime.timedelta(hours=2))
        mesh = init_device_mesh("cuda", (1, world), mesh_dim_names=("data", "model"))
    main_rank = rank == 0
    say = (lambda *a: print(*a, flush=True)) if main_rank else (lambda *a: None)

    from llamascopium import Initializer, InitializerConfig, Trainer, TrainerConfig
    from llamascopium.models.clt import CLTConfig
    from llamascopium.utils.misc import calculate_activation_norm

    torch.manual_seed(cfg.get("seed", 42))
    torch.backends.cuda.matmul.allow_tf32 = True
    out = args.out or HERE / "runs" / (cfg["name"] + ("-dry-run" if args.dry_run else ""))
    if main_rank:
        out.mkdir(parents=True, exist_ok=True)
        (out / "config.json").write_text(json.dumps({**cfg, "world_size": world, "git_commit": T.git_commit()},
                                                    indent=2, default=str))
    t_start = time.time()
    layers = cfg["layers"]
    assert layers == list(range(len(layers))), "a CLT needs consecutive layers from 0"
    hooks_in = [cfg["hook_in"].format(layer=l) for l in layers]
    hooks_out = [cfg["hook_out"].format(layer=l) for l in layers]
    hooks = [h for pair in zip(hooks_in, hooks_out) for h in pair]
    keys = [*hooks, "tokens", "mask"]
    say(f"[clt] {cfg['name']}: {len(layers)} layers, d_sae {cfg['d_sae']} per layer, {cfg['act_fn']} k={cfg['top_k']}, "
        f"{cfg['total_training_tokens']:,} tokens, {world} GPU(s) -> {out}")

    resume_dir = out / "resume"
    resume = None
    if args.resume and (resume_dir / "DONE").exists():
        resume = torch.load(resume_dir / f"rank{rank}.pt", map_location="cpu", weights_only=False)
        if main_rank:
            # Windows read before the checkpoint are skipped (as train.py --resume).
            T.DATA_STATE["skip"] = T.DATA_STATE["windows"] = resume["windows"]
        say(f"[clt] resuming at step {resume['step']:,}, {resume['tokens']:,} tokens")

    # Rank 0 makes the activations; every rank gets the same batches.
    it = None
    if main_rank:
        model, stream = T.build_stream(cfg, hooks)
        it = iter(stream)
        norms = (resume["norms"] if resume is not None
                 else calculate_activation_norm(it, hooks, batch_num=cfg.get("norm_batches", 8)))
        first = next(it)
        meta = [norms, {k: (tuple(first[k].shape), first[k].dtype) for k in keys}]
    else:
        model, meta = None, [None, None]
    if world > 1:
        dist.broadcast_object_list(meta, src=0)
    norms, shapes = meta
    bufs = {k: torch.empty(s, dtype=d, device="cuda") for k, (s, d) in shapes.items()}

    def get_batch(local):
        if main_rank:
            for k in keys:
                bufs[k].copy_(local[k])
        if world > 1:
            for k in keys:
                dist.broadcast(bufs[k], src=0)
            from torch.distributed.tensor import DTensor, Replicate

            return {k: DTensor.from_local(v, mesh, [Replicate(), Replicate()]) for k, v in bufs.items()}
        return dict(bufs)

    batch = get_batch(first if main_rank else None)
    t_model = time.time()
    say(f"[clt] model + norms ready in {t_model - t_start:.0f}s; batch {cfg['batch_size']} tokens")

    sae_cfg = CLTConfig(
        hook_points_in=hooks_in,
        hook_points_out=hooks_out,
        d_model=cfg["d_model"],
        expansion_factor=cfg["d_sae"] / cfg["d_model"],
        act_fn=cfg["act_fn"],
        top_k=cfg["top_k"],
        norm_activation="dataset-wise",
        # Sparse (CSR) decoding: with k of d_sae * n_layers features active, a dense decode wastes
        # almost all of its work.
        decode_with_csr=cfg.get("decode_with_csr", False),
        dtype=torch.float32,
        device="cuda",
    )
    # llamascopium's CLT has no decoder-transpose encoder init or decoder norm search: uniform init
    # as in Anthropic's CLT paper, encoder +-1/sqrt(d_sae), decoder +-1/sqrt(n_layers * d_model).
    init_cfg = InitializerConfig(
        grid_search_init_norm=False,
        init_encoder_with_decoder_transpose=False,
        encoder_uniform_bound=1 / math.sqrt(cfg["d_sae"]),
        decoder_uniform_bound=1 / math.sqrt(len(layers) * cfg["d_model"]),
        bias_init_method=cfg.get("bias_init_method", "all_zero"),
    )
    sae = Initializer(init_cfg).initialize_sae_from_config(
        sae_cfg, activation_stream=[batch], activation_norm=norms, device_mesh=mesh
    )
    tcfg = cfg["trainer"]
    tr = Trainer(TrainerConfig(**tcfg, total_training_tokens=cfg["total_training_tokens"], n_checkpoints=0,
                               log_frequency=cfg["log_every"], exp_result_path=str(out)))
    tr._initialize_trainer(sae, [batch], None)
    tr._initialize_optimizer(sae)
    if tcfg.get("auxk_coefficient"):
        tr._initialize_dead_statistics(sae)
    n_params = sum(p.numel() for p in sae.parameters())

    def shard(t):
        return t.to_local() if hasattr(t, "to_local") else t

    def to_local_tree(x, dtype=None):
        """This process's part of a (nested) state, copied to the CPU: a GPU copy would not fit."""
        if isinstance(x, torch.Tensor):
            t = (shard(x) if hasattr(x, "to_local") else x).detach().cpu()
            return t.to(dtype) if dtype is not None and t.is_floating_point() else t
        if isinstance(x, dict):
            return {k: to_local_tree(v, dtype) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return type(x)(to_local_tree(v, dtype) for v in x)
        return x

    def like(template, loaded):
        """loaded (a local tensor) as a tensor like template (a DTensor or a plain tensor)."""
        if hasattr(template, "to_local"):
            from torch.distributed.tensor import DTensor

            return DTensor.from_local(loaded.to(template.device, template.dtype), template.device_mesh,
                                      template.placements, run_check=False)
        return loaded.to(template.device, template.dtype)

    def save_resume(step: int, tokens: int) -> None:
        t0 = time.time()
        resume_dir.mkdir(parents=True, exist_ok=True)
        if world > 1:
            dist.barrier()
        if main_rank:
            (resume_dir / "DONE").unlink(missing_ok=True)
        if world > 1:
            dist.barrier()
        state = {"step": step, "tokens": tokens, "windows": T.DATA_STATE["windows"], "norms": norms,
                 "sae": to_local_tree(sae.state_dict()), "optimizer": to_local_tree(tr.optimizer.state_dict()),
                 "scheduler": tr.scheduler.state_dict(), "cur_step": tr.cur_step, "cur_tokens": tr.cur_tokens,
                 "dead": {k: to_local_tree(getattr(tr, k)) for k in ("tokens_since_last_activation", "is_dead")
                          if hasattr(tr, k)}}
        tmp = resume_dir / f"rank{rank}.pt.tmp"
        # About 21 GB per process at full size: drop the old checkpoint first so that two never
        # share the disk (a crash while writing leaves none; DONE is only written once all are).
        (resume_dir / f"rank{rank}.pt").unlink(missing_ok=True)
        torch.save(state, tmp)
        tmp.replace(resume_dir / f"rank{rank}.pt")
        del state
        if world > 1:
            dist.barrier()
        if main_rank:
            (resume_dir / "DONE").write_text(f"{tokens}\n")
        say(f"[clt] checkpoint at {tokens:,} tokens ({time.time() - t0:.0f}s)")

    def save_ranks(d: Path, tokens: int, dtype=None) -> None:
        d.mkdir(parents=True, exist_ok=True)
        torch.save({"tokens": tokens, "norms": norms, "world": world,
                    "sae": to_local_tree(sae.state_dict(), dtype)}, d / f"rank{rank}.pt")
        if main_rank:
            sae.cfg.save_hyperparameters(d)

    def save_snapshot(tokens: int) -> None:
        d = out / f"snap-{tokens // 1_000_000}M"
        save_ranks(d, tokens, torch.bfloat16)  # bf16 to save disk (the resume checkpoint keeps float32)
        say(f"[clt] weights snapshot at {tokens:,} tokens -> {d}")

    if resume is not None:
        with torch.no_grad():
            for k, v in sae.state_dict().items():
                shard(v).copy_(resume["sae"][k].to(v.dtype))
        params = [p for g in tr.optimizer.param_groups for p in g["params"]]
        osd = resume["optimizer"]
        for idx, st in osd["state"].items():
            p = params[int(idx)]
            for k, v in list(st.items()):
                if isinstance(v, torch.Tensor) and v.dim() > 0:
                    st[k] = like(p, v)
        tr.optimizer.load_state_dict(osd)
        tr.scheduler.load_state_dict(resume["scheduler"])
        tr.cur_step, tr.cur_tokens = resume["cur_step"], resume["cur_tokens"]
        for k, v in resume["dead"].items():
            setattr(tr, k, like(getattr(tr, k), v))
    t_init = time.time()
    say(f"[clt] initialized {n_params / 1e9:.2f}B parameters in {t_init - t_model:.0f}s; "
        f"rank 0 mem {torch.cuda.memory_allocated() / 2**30:.1f} GiB")

    def full(t):
        return t.full_tensor() if hasattr(t, "full_tensor") else t

    @torch.no_grad()
    def layer_metrics(b) -> tuple[list[float], list[float]]:
        """Explained variance and L0 per layer on one (normalized) batch."""
        x, enc_kw, dec_kw = sae.prepare_input(b)
        acts = sae.encode(x, **enc_kw)
        recon = full(sae.decode(acts, **dec_kw)).float()  # (layers, batch, d_model)
        label = full(sae.prepare_label(b)).float()
        var = (label - label.mean(1, keepdim=True)).pow(2).sum((1, 2))
        ev = 1 - (label - recon).pow(2).sum((1, 2)) / var
        l0 = full(acts.gt(0).float().sum(-1)).mean(0)  # (layers,); reduce before gathering: acts are large
        return ev.tolist(), l0.tolist()

    total = cfg["total_training_tokens"]
    amp = getattr(torch, str(tcfg.get("amp_dtype", "bfloat16")).replace("torch.", ""))
    tokens = resume["tokens"] if resume else 0
    step = resume["step"] if resume else 0
    tokens_start = tokens
    del resume
    every = cfg.get("checkpoint_every_tokens", 0)
    next_ckpt = (tokens // every + 1) * every if every else None
    snaps = sorted(t for t in cfg.get("snapshot_tokens", []) if t > tokens)
    wait_s = 0.0
    warmup_steps = cfg.get("timing_warmup_steps", 20)
    t_steady, tokens_steady0 = None, 0
    torch.cuda.reset_peak_memory_stats()
    metrics_file = (out / "metrics.jsonl").open("a" if args.resume else "w") if main_rank else None
    last = {}
    t_loop = time.time()
    while tokens < total:
        n = cfg["batch_size"]
        log_now = (step + 1) % cfg["log_every"] == 0
        b = sae.normalize_activations(batch)
        sae.train()
        with torch.autocast(device_type="cuda", dtype=amp):
            ctx = tr._training_step(sae, b)
        ctx["loss"].backward()
        tr.optimizer.step()
        tr.optimizer.zero_grad()
        tr.scheduler.step()
        tr.cur_step += 1
        tr.cur_tokens += n
        loss = float(full(ctx["loss"]).detach()) if log_now else None
        del ctx
        if log_now:
            with torch.autocast(device_type="cuda", dtype=amp):
                ev, l0 = layer_metrics(b)
            last = {"loss": loss, "ev": ev, "l0": l0}
        del b
        step += 1
        tokens += n
        if snaps and tokens >= snaps[0] and tokens < total:
            save_snapshot(snaps.pop(0))
        if next_ckpt is not None and tokens >= next_ckpt and tokens < total:
            save_resume(step, tokens)
            next_ckpt += every
        if t_steady is None and step >= warmup_steps:
            torch.cuda.synchronize()
            t_steady, tokens_steady0 = time.time(), tokens
        if log_now and main_rank:
            elapsed = time.time() - t_loop
            metrics_file.write(json.dumps({"step": step, "tokens": tokens, **last}) + "\n")
            metrics_file.flush()
            say(f"[clt] step {step} tokens {tokens:,}/{total:,} ({(tokens - tokens_start) / elapsed:,.0f} tok/s; activation gen "
                f"{wait_s / elapsed:.0%}) loss {loss:.4f} EV mean {sum(ev) / len(ev):.3f} min {min(ev):.3f} "
                f"L0/layer mean {sum(l0) / len(l0):.1f} peak {torch.cuda.max_memory_allocated() / 2**30:.1f} GiB")
        if tokens >= total:
            break
        torch.cuda.synchronize()
        t0 = time.time()
        local = None
        if main_rank:
            try:
                local = next(it)
            except StopIteration:
                say("[clt] dataset ended")
                break
        batch = get_batch(local)
        torch.cuda.synchronize()
        wait_s += time.time() - t0
    torch.cuda.synchronize()
    t_end = time.time()
    if not args.no_save:
        sae.cfg.save_hyperparameters(out)
        if world > 1:
            # Each process's part, unfolded: a gathered DCP save with the norms folded in ran out of
            # memory at full size (and folding changes which features win TopK; see
            # eval/clt_to_circuit_tracer.py, which converts the merged weights with --unfolded).
            save_ranks(out / "final", tokens)
            dist.barrier()
        else:
            sae.save_pretrained(save_path=out)
    t_saved = time.time()
    loop_s = t_end - t_loop
    steady = (tokens - tokens_steady0) / (t_end - t_steady) if t_steady else tokens / loop_s
    # (with checkpoints, steady includes their write time)
    peak = torch.tensor([torch.cuda.max_memory_allocated() / 2**30], device="cuda")
    if world > 1:
        dist.all_reduce(peak, op=dist.ReduceOp.MAX)
    if main_rank:
        summary = {
            "name": cfg["name"], "gpu": torch.cuda.get_device_name(0), "host": platform.node(), "world_size": world,
            "layers": layers, "d_sae": cfg["d_sae"], "act_fn": cfg["act_fn"], "top_k": cfg["top_k"],
            "n_params": n_params, "tokens_trained": tokens, "steps": step, "batch_size": cfg["batch_size"],
            "time_s": {"model_and_norms": round(t_model - t_start, 1), "init": round(t_init - t_model, 1),
                       "train_loop": round(loop_s, 1), "activation_generation": round(wait_s, 1),
                       "training_steps": round(loop_s - wait_s, 1), "save": round(t_saved - t_end, 1)},
            "tokens_per_s": round(tokens / loop_s, 1),
            "training_step_tokens_per_s": round(tokens / max(loop_s - wait_s, 1e-9), 1),
            "steady_tokens_per_s": round(steady, 1),
            "peak_gpu_mem_gib_max_rank": round(float(peak), 2),
            "estimate_hours": {f"{m}M": round(m * 1e6 / steady / 3600, 2) for m in (100, 200, 500)},
            "final_metrics": last,
        }
        (out / "summary.json").write_text(json.dumps(summary, indent=2))
        say(f"[clt] done: {tokens:,} tokens, {steady:,.0f} tok/s steady, peak {float(peak):.1f} GiB/GPU, "
            f"200M tokens ~{summary['estimate_hours']['200M']} h")
    if world > 1:
        dist.destroy_process_group()


if __name__ == "__main__":
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    main()
