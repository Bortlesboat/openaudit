#!/usr/bin/env python
"""Score one variant in one graph setting on every GPU of this machine (a pod or a workstation).

Downloads only the weights that the variant needs from the Hugging Face repo, splits the prompts
into one shard per GPU, runs eval/run_eval.py on each, and waits. The fetch and logs scripts read
the shards (OUT/s0 ... OUT/sN) as one run.

  python run_variant.py --variant neurons-recon --setting mlp
  python run_variant.py --variant plt --setting lorsa --gpus 0,1 -- --update-interval 4
  python run_variant.py --variant plt --graphs
  python run_variant.py --list

Settings: mlp (MLP errors only, the published eval), and the experimental lorsa (Lorsa replaces
attention) and attnerr (each attention layer's output as an error node), not part of the eval. --graphs also saves each prompt's pruned graph in Neuronpedia's format
(OUT/sN/graphs/<id>.json.gz). Arguments after `--` go to run_eval.py. Needs a Hugging Face token with
read access to the repo (`hf auth login`, or HF_TOKEN).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "neuronpedia-org/circuit-tracing-fidelity"
MODEL_DIR = "gemma-2-2b"

# Each variant: the repo folders it needs, and its replacement spec ({w} is the local weights dir).
# Neuron variants use the corrections fitted with the fixed per-layer post-MLP norm scale.
FIXED = f"{MODEL_DIR}/mlp-neurons-k64-corrections-fixed-scale"
# Neuronpedia source sets with dashboards for the features (none for the neuron variants).
SOURCE_SETS = {"plt": "openaudit-plt-16k", "skip-plt": "openaudit-skip-plt-16k", "clt": "openaudit-clt-16k"}
VARIANTS = {
    "plt": ([f"{MODEL_DIR}/llamascopium/plt"], "transcoders:{w}/" + f"{MODEL_DIR}/llamascopium/plt"),
    "skip-plt": ([f"{MODEL_DIR}/llamascopium/skip-plt"], "skip:{w}/" + f"{MODEL_DIR}/llamascopium/skip-plt"),
    "clt": ([f"{MODEL_DIR}/clt"], "clt:{w}/" + f"{MODEL_DIR}/clt"),
    "neurons": ([FIXED], "neurons"),
    "neurons-recon": ([FIXED], "neurons:{w}/" + f"{FIXED}/recon"),
    "neurons-skip": ([FIXED], "neurons:{w}/" + f"{FIXED}/skip"),
    "neurons-recon-skip": ([FIXED], "neurons:{w}/" + f"{FIXED}/recon_skip"),
}
LORSA = f"{MODEL_DIR}/lorsa"
SETTINGS = ("mlp", "lorsa", "attnerr")


def gpus() -> list[str]:
    out = subprocess.run(["nvidia-smi", "--query-gpu=index", "--format=csv,noheader"], capture_output=True, text=True)
    return [g.strip() for g in out.stdout.splitlines() if g.strip()]


def download(folders: list[str], weights: Path) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(REPO, local_dir=weights, allow_patterns=[f"{f}/*" for f in folders])


def spec_of(variant: str, setting: str, weights: Path) -> str:
    spec = VARIANTS[variant][1].format(w=weights)
    if setting == "lorsa":
        return f"transcoders:{weights}/{LORSA}+{spec}"
    if setting == "attnerr":
        return f"{spec}+attnerr"
    return spec


def main() -> None:
    argv = sys.argv[1:]
    extra = argv[argv.index("--") + 1 :] if "--" in argv else []
    argv = argv[: argv.index("--")] if "--" in argv else argv
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--variant", choices=sorted(VARIANTS))
    ap.add_argument("--setting", choices=SETTINGS, default="mlp")
    ap.add_argument("--prompts", type=Path, default=HERE / "runs" / "prompts-hybrid.json")
    ap.add_argument("--weights", type=Path, default=HERE / "runs" / "weights", help="Local copy of the repo")
    ap.add_argument("--out", type=Path, help="Default: runs/graphs/<setting>/<variant>")
    ap.add_argument("--gpus", help="Comma-separated GPU indexes. Default: all")
    ap.add_argument("--graphs", action="store_true", help="Save each pruned graph in Neuronpedia's format")
    ap.add_argument("--source-sets", action="store_true",
                    help="With --graphs: link PLT, skip PLT and CLT features to their Neuronpedia dashboards")
    ap.add_argument("--list", action="store_true", help="List the variants and settings")
    a = ap.parse_args(argv)
    if a.list or not a.variant:
        print("variants:", " ".join(VARIANTS), "\nsettings:", " ".join(SETTINGS))
        return

    folders = VARIANTS[a.variant][0] + ([LORSA] if a.setting == "lorsa" else [])
    download(folders, a.weights)
    env = dict(os.environ, PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True")
    if a.variant.startswith("neurons"):
        env |= {"NEURON_POST_SCALE": "fixed", "NEURON_FIXED_SCALE": str(a.weights / FIXED / "post-scale.safetensors")}

    prompts = json.loads(a.prompts.read_text())["prompts"]
    devices = a.gpus.split(",") if a.gpus else gpus()
    out = a.out or HERE / "runs" / "graphs" / a.setting / a.variant
    spec = spec_of(a.variant, a.setting, a.weights)
    procs = []
    for i, gpu in enumerate(devices):
        shard = prompts[i :: len(devices)]
        if not shard:
            continue
        d = out / f"s{i}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "prompts.json").write_text(json.dumps({"prompts": shard}))
        cmd = [sys.executable, str(HERE / "eval" / "run_eval.py"), "--dtype", "bfloat16", "--batch-size", "8",
               "--prompts", str(d / "prompts.json"), "--replacement", spec, "--out", str(d), *extra]
        if a.graphs:
            cmd += ["--save-graphs", "--graph-name", f"{a.variant}-{a.setting}"]
            if a.source_sets and a.variant in SOURCE_SETS:
                cmd += ["--graph-source-set", SOURCE_SETS[a.variant]]
        log = open(d / "run.log", "w")
        procs.append((i, subprocess.Popen(cmd, cwd=HERE, env=env | {"CUDA_VISIBLE_DEVICES": gpu}, stdout=log, stderr=log)))
        print(f"s{i}: GPU {gpu}, {len(shard)} prompts -> {d}")
    failed = [i for i, p in procs if p.wait() != 0]
    if failed:
        sys.exit(f"shards {failed} failed: see their run.log")
    print(f"done: {out}")


if __name__ == "__main__":
    main()
