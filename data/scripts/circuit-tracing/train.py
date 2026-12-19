#!/usr/bin/env python
"""Train the replacement layers that attribution graphs (circuit tracing) are built from.

One config per variant, in configs/. The pilot variant trains per-layer transcoders (PLTs): for each
layer, a sparse dictionary that reads the MLP's input (ln2.hook_normalized) and writes the MLP's output
(hook_mlp_out), the hooks circuit-tracer uses for Gemma 2 2B. All layers train in one run, on the same
batches: the model runs once per batch and every layer's transcoder takes a step on it.

Activations are made on the fly from a streamed text dataset, packed into full context windows. The
run writes, in --out:
  layer_XX/              each layer's weights (activation scale folded in) and config
  metrics.jsonl          per-layer training metrics every log_every steps
  summary.json           tokens/sec, peak GPU memory, wall time, final metrics, 500M-token estimate
  resume.pt              the latest checkpoint (every checkpoint_every_tokens), for --resume

With `dataset.prefetch: true`, the dataset's data_files are downloaded to local disk first (with
retries), so a long run doesn't depend on the network: a failed request mid-stream ended a run once.

Uses the vendored llamascopium in vendor/ (see vendor/README.md), which setup.sh installs into .venv.

  ./setup.sh                                          # makes .venv
  .venv/bin/python train.py --check                   # imports only
  .venv/bin/python train.py --config configs/plt-topk-gemma-2-2b-pilot.yaml --dry-run
  .venv/bin/python train.py --config configs/plt-topk-gemma-2-2b-pilot.yaml --out runs/pilot
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent

# Smaller settings for --dry-run: two layers, a small dictionary and a few batches, to check the
# pipeline end to end on any GPU.
DRY_RUN = {
    "layers": [0, 1],
    "d_sae": 2048,
    "total_training_tokens": 200_000,
    "batch_size": 1024,
    "buffer_size": 4096,
    "context_size": 128,
    "model_batch_size": 4,
    "log_every": 10,
    "norm_batches": 2,
}


def check_imports() -> None:
    """Import the training and attribution paths of the vendored llamascopium."""
    import torch

    import llamascopium  # noqa: F401
    from llamascopium.circuits import attribute, prune_attribution  # noqa: F401
    from llamascopium.models.clt import CrossLayerTranscoder  # noqa: F401
    from llamascopium.models.lorsa import LowRankSparseAttention  # noqa: F401
    from llamascopium.models.sae import SparseAutoEncoder  # noqa: F401
    from llamascopium.runners.train import train_clt, train_lorsa, train_sae  # noqa: F401
    from llamascopium.trainer import Trainer  # noqa: F401

    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none"
    print(f"llamascopium imports ok: torch {torch.__version__}, cuda {torch.cuda.is_available()}, gpu {gpu}")


def load_config(path: Path, dry_run: bool, overrides: dict[str, Any]) -> dict[str, Any]:
    import yaml

    cfg = yaml.safe_load(path.read_text())
    if dry_run:
        cfg.update(DRY_RUN)
    cfg.update({k: v for k, v in overrides.items() if v is not None})
    if cfg["layers"] == "all":
        cfg["layers"] = list(range(cfg["n_layers"]))
    return cfg


def top_k_for(cfg: dict[str, Any], layer: int) -> int:
    """top_k is one k for every layer, or a list with one k per layer of the model."""
    k = cfg.get("top_k", 50)
    return int(k[layer]) if isinstance(k, list) else int(k)


def git_commit() -> str | None:
    if os.environ.get("GIT_COMMIT"):  # for copies run outside the repo, such as on a GPU pod
        return os.environ["GIT_COMMIT"]
    try:
        return subprocess.check_output(
            ["git", "-C", str(HERE), "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return None


# Context windows handed to the model so far, and how many to skip when resuming.
DATA_STATE = {"windows": 0, "skip": 0}


def prefetch_files(ds_cfg: dict[str, Any]) -> dict[str, list[str]]:
    """Download the dataset's data_files to the local Hugging Face cache, retrying on errors."""
    from huggingface_hub import hf_hub_download

    out: dict[str, list[str]] = {}
    for split, files in ds_cfg["data_files"].items():
        for f in [files] if isinstance(files, str) else files:
            for attempt in range(12):
                try:
                    path = hf_hub_download(ds_cfg["path"], f, repo_type="dataset", revision=ds_cfg.get("revision"))
                    break
                except Exception as e:  # network errors: wait and retry, up to about an hour in all
                    wait = min(600, 15 * 2**attempt)
                    print(f"[train] download of {f} failed ({e!r:.200}); retrying in {wait}s", flush=True)
                    time.sleep(wait)
            else:
                raise RuntimeError(f"could not download {f}")
            out.setdefault(split, []).append(path)
    return out


def packed_windows(cfg: dict[str, Any], tokenizer):
    """Token windows of context_size from a streamed text dataset, packed with no padding.

    Each document gets a BOS token, documents are joined, and the joined stream is cut into windows
    of context_size - 1 tokens, each with a BOS in front. BOS positions are not trained on.
    """
    import datasets
    import torch

    ds_cfg = cfg["dataset"]
    if ds_cfg.get("prefetch"):
        assert ds_cfg.get("data_files"), "dataset.prefetch needs dataset.data_files"
        ds = datasets.load_dataset("json", data_files=prefetch_files(ds_cfg), split=ds_cfg.get("split", "train"),
                                   streaming=True)
    else:
        ds = datasets.load_dataset(
            ds_cfg["path"],
            name=ds_cfg.get("name"),
            data_files=ds_cfg.get("data_files"),
            split=ds_cfg.get("split", "train"),
            streaming=True,
        )
    text_column = ds_cfg.get("text_column", "text")
    ds = ds.select_columns([text_column])
    if ds_cfg.get("skip_documents"):
        ds = ds.skip(ds_cfg["skip_documents"])
    bos = tokenizer.bos_token_id
    n = cfg["context_size"] - 1

    def pack(batch: dict[str, list]) -> dict[str, list]:
        ids = tokenizer(batch[text_column], add_special_tokens=False)["input_ids"]
        flat = [t for doc in ids for t in [bos, *doc]]
        # The last partial window of each map batch is dropped (under 1% of tokens).
        return {"tokens": [[bos, *flat[i : i + n]] for i in range(0, len(flat) - n + 1, n)]}

    ds = ds.map(pack, batched=True, batch_size=256, remove_columns=[text_column])
    loader = torch.utils.data.DataLoader(
        ds.with_format("torch"),
        batch_size=cfg["model_batch_size"],
        num_workers=cfg.get("num_workers", 2),
        pin_memory=True,
    )
    skipped = 0
    for batch in loader:
        n_win = len(batch["tokens"])
        if skipped < DATA_STATE["skip"]:  # resuming: these windows were read before the checkpoint
            skipped += n_win
            continue
        DATA_STATE["windows"] += n_win
        yield batch["tokens"]


def build_stream(cfg: dict[str, Any], hooks: list[str]):
    """The model, and a stream of shuffled batches of activations at every hook point.

    Batches are dicts of hook -> (batch_size, d_model) activations, plus "tokens" and "mask", the
    format llamascopium's SAEs and Trainer take.
    """
    import torch

    from llamascopium import LanguageModelConfig, load_model

    model = load_model(
        LanguageModelConfig(
            model_name=cfg["model"],
            device="cuda",
            dtype=cfg.get("model_dtype", "torch.bfloat16"),
            backend="transformer_lens",
            max_length=cfg["context_size"],
            prepend_bos=True,
        )
    )
    model.eval()
    for p in model.parameters():
        p.requires_grad_(False)
    bos = model.tokenizer.bos_token_id
    bs = cfg["batch_size"]
    cap = cfg.get("buffer_size", 0)
    gen = torch.Generator(device="cuda").manual_seed(cfg.get("seed", 42))

    def context_stream():
        """Whole context windows, (contexts, context_size, d_model), for attention replacements."""
        n_ctx = max(1, bs // cfg["context_size"])
        buf: list[torch.Tensor] = []
        for tokens in packed_windows(cfg, model.tokenizer):
            buf.extend(tokens.unbind(0))
            while len(buf) >= n_ctx:
                chunk, buf[:] = torch.stack(buf[:n_ctx]).to("cuda", non_blocking=True), buf[n_ctx:]
                with torch.no_grad():
                    _, cache = model.run_with_cache_until(chunk, names_filter=hooks, until=hooks[-1])
                batch = {h: cache[h] for h in hooks}
                batch["tokens"] = chunk
                batch["mask"] = chunk.ne(bos).int()  # BOS positions are not trained on
                del cache
                yield batch

    if cfg.get("kind", "plt") == "lorsa":
        return model, context_stream()

    def stream():
        keys = [*hooks, "tokens"]
        buf: dict[str, list[torch.Tensor]] = {k: [] for k in keys}
        n_buf = 0
        for tokens in packed_windows(cfg, model.tokenizer):
            tokens = tokens.to("cuda", non_blocking=True)
            with torch.no_grad():
                _, cache = model.run_with_cache_until(tokens, names_filter=hooks, until=hooks[-1])
            keep = tokens.ne(bos)
            for h in hooks:
                buf[h].append(cache[h][keep])
            buf["tokens"].append(tokens[keep])
            n_buf += int(keep.sum())
            del cache
            if n_buf < cap:
                continue
            # Shuffle the buffer, hand out half of it in batches, keep the rest to mix with new tokens.
            perm = torch.randperm(n_buf, device="cuda", generator=gen)
            full = {}
            for k in keys:
                chunks, buf[k] = buf[k], []
                full[k] = torch.cat(chunks)[perm]
                del chunks
            n_out = (n_buf // 2) // bs * bs
            for i in range(0, n_out, bs):
                batch = {k: full[k][i : i + bs] for k in keys}
                batch["mask"] = torch.ones(bs, dtype=torch.int, device="cuda")
                yield batch
            # Copy the rest out, so the shuffled buffer is freed once its batches are used.
            for k in keys:
                buf[k] = [full[k][n_out:].clone()]
            n_buf -= n_out
            del full

    return model, stream()


def layer_batch(batch: dict[str, Any], hook_in: str, hook_out: str) -> dict[str, Any]:
    out = {hook_in: batch[hook_in], hook_out: batch[hook_out], "tokens": batch["tokens"]}
    if "mask" in batch:
        out["mask"] = batch["mask"]
    return out


def init_replacement(cfg: dict[str, Any], layer: int, model, sample: dict[str, Any], norms: dict[str, float]):
    """A freshly initialized replacement layer for one layer, of the config's kind."""
    import torch

    import variants
    from llamascopium import Initializer, InitializerConfig, SAEConfig

    kind = cfg.get("kind", "plt")
    if kind == "lorsa":
        sae_cfg = variants.lorsa_config(model, layer, cfg)
        # As llamascopium's Lorsa example: uniform init, query/key heads copied from the model's attention.
        init_cfg = InitializerConfig(
            grid_search_init_norm=False,
            init_encoder_with_decoder_transpose=False,
            initialize_lorsa_with_mhsa=True,
            model_layer=layer,
            decoder_uniform_bound=1 / math.sqrt(cfg["d_model"]),
            encoder_uniform_bound=1 / math.sqrt(cfg["d_sae"]),
        )
    elif kind in ("plt", "skip_plt"):
        sae_cfg = SAEConfig(
            hook_point_in=cfg["hook_in"].format(layer=layer),
            hook_point_out=cfg["hook_out"].format(layer=layer),
            d_model=cfg["d_model"],
            expansion_factor=cfg["d_sae"] / cfg["d_model"],
            act_fn=cfg["act_fn"],
            top_k=top_k_for(cfg, layer),
            norm_activation="dataset-wise",
            use_triton_kernel=cfg.get("use_triton_kernel", False),
            dtype=torch.float32,
            device="cuda",
        )
        init_cfg = InitializerConfig(
            grid_search_init_norm=cfg.get("grid_search_init_norm", True),
            init_encoder_with_decoder_transpose=True,
            bias_init_method=cfg.get("bias_init_method", "all_zero"),
        )
    else:
        raise ValueError(f"unknown kind {kind!r}")
    sae = Initializer(init_cfg).initialize_sae_from_config(
        sae_cfg, activation_stream=[sample], activation_norm=norms, model=model
    )
    if kind == "skip_plt":
        # llamascopium builds its own class from the config: move the initialized weights into our
        # SkipTranscoder, whose W_skip starts at zero.
        skip = variants.SkipTranscoder(sae.cfg)
        skip.load_state_dict(sae.state_dict(), strict=False)
        skip.dataset_average_activation_norm = sae.dataset_average_activation_norm
        sae = skip
    return sae


def save_resume(out: Path, units, norms: dict[str, float], step: int, tokens: int) -> None:
    """Write everything --resume needs to out/resume.pt (written to a temporary file, then renamed)."""
    import torch

    t0 = time.time()
    state = {"step": step, "tokens": tokens, "windows": DATA_STATE["windows"], "norms": norms, "layers": {}}
    for l, sae, tr in units:
        st = {"sae": sae.state_dict(), "optimizer": tr.optimizer.state_dict(), "scheduler": tr.scheduler.state_dict(),
              "cur_step": tr.cur_step, "cur_tokens": tr.cur_tokens}
        for k in ("tokens_since_last_activation", "is_dead"):
            if hasattr(tr, k):
                st[k] = getattr(tr, k)
        state["layers"][l] = st
    tmp = out / "resume.pt.tmp"
    torch.save(state, tmp)
    tmp.replace(out / "resume.pt")
    print(f"[train] checkpoint at {tokens:,} tokens ({time.time() - t0:.0f}s)", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path)
    ap.add_argument("--out", type=Path, help="Output folder. Default: runs/<config name>[-dry-run]")
    ap.add_argument("--check", action="store_true", help="Only import the vendored llamascopium and exit")
    ap.add_argument("--dry-run", action="store_true", help="Tiny run (2 layers, 200k tokens) to test the pipeline")
    ap.add_argument("--layers", type=lambda s: [int(x) for x in s.split(",")], help="Comma-separated layers")
    ap.add_argument("--tokens", type=int, dest="total_training_tokens", help="Training tokens")
    ap.add_argument("--d-sae", type=int, dest="d_sae")
    ap.add_argument("--top-k", type=int, dest="top_k")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="Override a config value (YAML value); dots reach into sections, e.g. --set trainer.lr=1e-4")
    ap.add_argument("--profile-at", type=int, help="Profile 3 steps from this step on, print the top GPU ops, and stop")
    ap.add_argument("--resume", action="store_true", help="Continue from --out/resume.pt, if there is one")
    args = ap.parse_args()

    if args.check:
        check_imports()
        return
    if args.config is None:
        ap.error("--config is required")

    cfg = load_config(
        args.config,
        args.dry_run,
        {"layers": args.layers, "total_training_tokens": args.total_training_tokens, "d_sae": args.d_sae, "top_k": args.top_k},
    )
    import yaml

    for kv in args.set:
        key, _, value = kv.partition("=")
        *path, last = key.split(".")
        node = cfg
        for part in path:
            node = node.setdefault(part, {})
        node[last] = yaml.safe_load(value)
    out = args.out or HERE / "runs" / (cfg["name"] + ("-dry-run" if args.dry_run else ""))
    out.mkdir(parents=True, exist_ok=True)

    import torch

    from llamascopium import Trainer, TrainerConfig
    from llamascopium.metrics import (
        ExplainedVarianceMetric,
        FrequencyMetric,
        GradientNormMetric,
        L0Metric,
        L2NormErrorMetric,
        LossMetric,
        MeanFeatureActMetric,
        ModelSpecificMetric,
    )
    from llamascopium.optim import clip_grad_norm
    from llamascopium.utils.misc import calculate_activation_norm

    assert torch.cuda.is_available(), "train.py needs a CUDA GPU"
    torch.manual_seed(cfg.get("seed", 42))
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True

    t_start = time.time()
    layers: list[int] = cfg["layers"]
    hooks_in = {l: cfg["hook_in"].format(layer=l) for l in layers}
    hooks_out = {l: cfg["hook_out"].format(layer=l) for l in layers}
    # The model runs only up to the last hook, so the deepest hook goes last.
    hooks = [h for l in sorted(layers) for h in (hooks_in[l], hooks_out[l])]

    (out / "config.json").write_text(
        json.dumps({**cfg, "git_commit": git_commit(), "argv": sys.argv}, indent=2, default=str)
    )
    print(f"[train] {cfg['name']} ({cfg.get('kind', 'plt')}): {len(layers)} layers, d_sae {cfg['d_sae']}, {cfg['act_fn']} k={cfg.get('top_k')}, "
          f"{cfg['total_training_tokens']:,} tokens -> {out}", flush=True)

    resume = None
    if args.resume and (out / "resume.pt").exists():
        resume = torch.load(out / "resume.pt", map_location="cuda", weights_only=False)
        # Windows read before the checkpoint are skipped. Activations that were in the shuffle buffer
        # but not yet trained on are lost (at most buffer_size tokens).
        DATA_STATE["skip"] = DATA_STATE["windows"] = resume["windows"]
        print(f"[train] resuming at step {resume['step']:,}, {resume['tokens']:,} tokens "
              f"(skipping {resume['windows']:,} windows)", flush=True)
    model, stream = build_stream(cfg, hooks)
    it = iter(stream)
    t_model = time.time()

    # Average activation norm per hook, for llamascopium's dataset-wise normalization.
    # Context batches (Lorsa) include BOS positions, whose activations are far larger: leave them out.
    norm_stream = (
        {h: b[h][b["mask"].bool()] for h in hooks} if b[hooks[0]].dim() == 3 else b for b in it
    )
    if resume is None:
        norms = calculate_activation_norm(norm_stream, hooks, batch_num=cfg.get("norm_batches", 8))
    else:
        norms = resume["norms"]  # the same normalization, and the stream continues where it stopped
    first = next(it)
    print(f"[train] model + norms ready in {time.time() - t_start:.0f}s; batch has {first['tokens'].numel()} tokens",
          flush=True)

    tcfg = cfg["trainer"]
    units = []
    for l in layers:
        sub = layer_batch(first, hooks_in[l], hooks_out[l])
        sae = init_replacement(cfg, l, model, sub, {h: norms[h] for h in (hooks_in[l], hooks_out[l])})
        trainer = Trainer(
            TrainerConfig(
                **tcfg,
                total_training_tokens=cfg["total_training_tokens"],
                n_checkpoints=0,
                log_frequency=cfg["log_every"],
                exp_result_path=str(out / f"layer_{l:02d}"),
            )
        )
        trainer._initialize_trainer(sae, [sub], None)
        trainer._initialize_optimizer(sae)
        if cfg.get("fused_adam", False):
            # Same Adam, one fused kernel per step instead of a kernel per op.
            for g in trainer.optimizer.param_groups:
                g["foreach"], g["fused"] = False, True
        if tcfg.get("auxk_coefficient"):
            trainer._initialize_dead_statistics(sae)
        trainer.metrics = [
            FrequencyMetric(sae),
            LossMetric(sae),
            MeanFeatureActMetric(sae),
            ExplainedVarianceMetric(sae),
            L0Metric(sae),
            L2NormErrorMetric(sae),
            ModelSpecificMetric(sae),
            GradientNormMetric(sae),
        ]
        # Compiling encode fuses its elementwise ops (decoder-norm scaling, TopK masking): about 1.35x
        # faster training steps on an RTX 5090, with the same training (README).
        if cfg.get("compile_encode", False):
            sae.encode = torch.compile(sae.encode)
        if resume is not None:
            st = resume["layers"][l]
            sae.load_state_dict(st["sae"])
            trainer.optimizer.load_state_dict(st["optimizer"])
            trainer.scheduler.load_state_dict(st["scheduler"])
            trainer.cur_step, trainer.cur_tokens = st["cur_step"], st["cur_tokens"]
            for k in ("tokens_since_last_activation", "is_dead"):
                if k in st:
                    setattr(trainer, k, st[k])
        units.append((l, sae, trainer))
    t_init = time.time()
    print(f"[train] initialized {len(units)} transcoders in {t_init - t_model:.0f}s; "
          f"mem {torch.cuda.memory_allocated() / 2**30:.1f} GiB", flush=True)

    total = cfg["total_training_tokens"]
    amp = getattr(torch, str(tcfg.get("amp_dtype", "bfloat16")).replace("torch.", ""))
    clip = tcfg.get("clip_grad_norm", 0.0)
    tokens = resume["tokens"] if resume else 0
    step = resume["step"] if resume else 0
    every = cfg.get("checkpoint_every_tokens", 0)
    next_ckpt = (tokens // every + 1) * every if every else None
    wait_s = 0.0  # time spent waiting for activations (model forward, data loading, shuffle)
    warmup_steps = cfg.get("timing_warmup_steps", 20)
    t_steady = None
    tokens_steady0 = tokens
    torch.cuda.reset_peak_memory_stats()
    batch = first
    last_metrics: dict[int, dict[str, float]] = {}
    metrics_file = (out / "metrics.jsonl").open("a" if resume else "w")
    del resume
    t_loop = time.time()

    prof = None
    while tokens < total:
        if args.profile_at is not None and step == args.profile_at:
            prof = torch.profiler.profile(activities=[torch.profiler.ProfilerActivity.CPU, torch.profiler.ProfilerActivity.CUDA])
            prof.__enter__()
        if prof is not None and step == args.profile_at + 3:
            torch.cuda.synchronize()
            prof.__exit__(None, None, None)
            print(prof.key_averages().table(sort_by="cuda_time_total", row_limit=25), flush=True)
            return
        n = int(batch["mask"].sum().item()) if "mask" in batch else batch["tokens"].numel()
        log_now = (step + 1) % cfg["log_every"] == 0
        # Metrics on a sample of steps (every metrics_every-th, and the logging step) to save time.
        metrics_now = log_now or step % cfg.get("metrics_every", 1) == 0
        for l, sae, tr in units:
            sub = sae.normalize_activations(layer_batch(batch, hooks_in[l], hooks_out[l]))
            sae.train()
            with torch.autocast(device_type="cuda", dtype=amp):
                ctx = tr._training_step(sae, sub)
            ctx["loss"].backward()
            if clip > 0 or metrics_now:
                ctx["grad_norm_before_clipping"] = clip_grad_norm(
                    [p for name, p in sae.named_parameters() if p.grad is not None and "log_jumprelu_threshold" not in name],
                    max_norm=clip if clip > 0 else math.inf,
                )
            if metrics_now:
              with torch.no_grad(), torch.autocast(device_type="cuda", dtype=amp):
                for m in tr.metrics:
                    ctx = {**ctx, **m.update(ctx)}
                if log_now:
                    vals: dict[str, float] = {}
                    for m in tr.metrics:
                        vals.update(m.compute())
                    vals["details/current_learning_rate"] = tr.optimizer.param_groups[0]["lr"]
                    last_metrics[l] = vals
            tr.optimizer.step()
            tr.optimizer.zero_grad()
            tr.scheduler.step()
            tr.cur_step += 1
            tr.cur_tokens += n
            del ctx, sub
        step += 1
        tokens += n

        if next_ckpt is not None and tokens >= next_ckpt and tokens < total:
            save_resume(out, units, norms, step, tokens)
            next_ckpt += every

        if step == warmup_steps:
            torch.cuda.synchronize()
            t_steady, tokens_steady0 = time.time(), tokens

        if log_now:
            elapsed = time.time() - t_loop
            for l in layers:
                metrics_file.write(json.dumps({"step": step, "tokens": tokens, "layer": l, **last_metrics[l]}) + "\n")
            metrics_file.flush()
            ev = [last_metrics[l].get("metrics/explained_variance", float("nan")) for l in layers]
            l0 = [last_metrics[l].get("metrics/l0", float("nan")) for l in layers]
            train_s = elapsed - wait_s
            print(
                f"[train] step {step} tokens {tokens:,}/{total:,} ({tokens / elapsed:,.0f} tok/s; "
                f"activation gen {wait_s / elapsed:.0%} of time, train steps {train_s / elapsed:.0%}) "
                f"EV mean {sum(ev) / len(ev):.3f} min {min(ev):.3f} L0 mean {sum(l0) / len(l0):.1f} "
                f"peak {torch.cuda.max_memory_allocated() / 2**30:.1f} GiB",
                flush=True,
            )

        if tokens >= total:
            break
        # Synchronize so that queued training kernels count as training time, not generation time.
        torch.cuda.synchronize()
        t0 = time.time()
        try:
            batch = next(it)
        except StopIteration:
            print("[train] dataset ended", flush=True)
            break
        torch.cuda.synchronize()
        wait_s += time.time() - t0

    torch.cuda.synchronize()
    t_end = time.time()
    metrics_file.close()

    for l, sae, tr in units:
        path = out / f"layer_{l:02d}"
        sae.cfg.save_hyperparameters(path)
        sae.save_pretrained(save_path=path, fold_activation_scale=True)
    t_saved = time.time()

    loop_s = t_end - t_loop
    steady_tps = (tokens - tokens_steady0) / (t_end - t_steady) if t_steady else tokens / loop_s
    summary = {
        "name": cfg["name"],
        "gpu": torch.cuda.get_device_name(0),
        "host": platform.node(),
        "layers": layers,
        "d_sae": cfg["d_sae"],
        "act_fn": cfg["act_fn"],
        "top_k": [top_k_for(cfg, l) for l in layers],
        "tokens_trained": tokens,
        "steps": step,
        "batch_size": cfg["batch_size"],
        "time_s": {
            "model_and_norms": round(t_model - t_start, 1),
            "init": round(t_init - t_model, 1),
            "train_loop": round(loop_s, 1),
            "activation_generation": round(wait_s, 1),
            "training_steps": round(loop_s - wait_s, 1),
            "save": round(t_saved - t_end, 1),
            "wall": round(t_saved - t_start, 1),
        },
        "tokens_per_s": round(tokens / loop_s, 1),
        # Each part alone: how fast the run would be if the other part took no time.
        "activation_generation_tokens_per_s": round(tokens / max(wait_s, 1e-9), 1),
        "training_step_tokens_per_s": round(tokens / max(loop_s - wait_s, 1e-9), 1),
        "steady_tokens_per_s": round(steady_tps, 1),
        "peak_gpu_mem_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        "peak_gpu_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2),
        "estimate_500M_tokens_h": round(500_000_000 / steady_tps / 3600, 2),
        "final_metrics": {str(l): last_metrics.get(l, {}) for l in layers},
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    ev = [last_metrics[l].get("metrics/explained_variance") for l in layers if l in last_metrics]
    l0 = [last_metrics[l].get("metrics/l0") for l in layers if l in last_metrics]
    print(f"[train] done: {tokens:,} tokens in {loop_s / 60:.1f} min ({steady_tps:,.0f} tok/s steady), "
          f"peak {summary['peak_gpu_mem_gib']} GiB, 500M tokens ~{summary['estimate_500M_tokens_h']} h", flush=True)
    if ev:
        print(f"[train] final EV per layer: {[round(x, 3) for x in ev]}", flush=True)
        print(f"[train] final L0 per layer: {[round(x, 1) for x in l0]}", flush=True)


if __name__ == "__main__":
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    # The activation buffer is freed and refilled in large blocks; this keeps it from fragmenting.
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    main()
