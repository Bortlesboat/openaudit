"""Scores a Natural Language Autoencoder (NLA) on NLABench.

  ./run.sh --nla you/your-nla --blocks 24          # all evals, then out/<nla>/results.json
  ./run.sh --nla you/your-nla --evals nla-taboo    # only these
  ./run.sh --nla you/your-nla --limit 5            # a quick test: 5 items for each set

Three stages, each of which can start again where it stopped: `capture` runs the subject model and
keeps the activations that the NLA reads, `read` gets the NLA's texts, and `judge` scores them. The
first two need a GPU with 24 GB or more. `judge` needs ANTHROPIC_API_KEY, and OPENROUTER_API_KEY if
a judge is not a Claude model.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import capture
import judging
import llm
import prepare
import scoring
import verbalize

HERE = Path(__file__).resolve().parent
SCHEMA = "openaudit.nlabench.results/1"
VERSION = "3.0"
INSTRUMENTS = json.loads((HERE / "instruments.json").read_text())
JUDGES = json.loads((HERE / "judges.json").read_text())
PINS = json.loads((HERE / "pins.json").read_text())
KNOWN = json.loads((HERE / "nlas.json").read_text())
STAGES = ("capture", "read", "judge")


def git(*args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(HERE), *args], capture_output=True, text=True, check=False
    )
    return out.stdout.strip()


def weights_file(names: list[str]) -> str:
    """The first weights file of the actor, which is at the root of its repo."""
    files = sorted(
        n
        for n in names
        if n.startswith("model") and n.endswith(".safetensors") and "/" not in n
    )
    if not files:
        raise SystemExit("the NLA has no model*.safetensors at the root")
    return files[0]


def resolve(args) -> dict:
    """The NLA: its files, the subject model and the blocks that it reads."""
    import yaml
    from huggingface_hub import HfApi, snapshot_download

    known = KNOWN.get(args.nla, {})
    local = Path(args.nla).exists()
    if local:
        path, revision = args.nla, None
    else:
        revision = (
            args.revision or known.get("revision") or HfApi().model_info(args.nla).sha
        )
        # The actor is at the root. `ar/` is the reconstructor, which no eval uses.
        # The judge needs no weights, only the files that tell which NLA it is.
        shards = ["model-*.safetensors"] if args.stages == "judge" else []
        path = snapshot_download(
            args.nla, revision=revision, ignore_patterns=["ar/*", *shards]
        )
    meta = yaml.safe_load((Path(path) / "nla_meta.yaml").read_text())
    blocks = args.blocks or meta.get("blocks") or known.get("blocks")
    if not blocks:
        raise SystemExit(
            "which blocks does the NLA read? Give --blocks, for example 24 or 8-35 "
            "(0 is the first block)"
        )
    model = args.model or known.get("model") or "Qwen/Qwen3-8B"
    # One file stands for the weights: the first one. (The index of the shards is the same for each
    # NLA of a model.)
    if local:
        file = weights_file([f.name for f in Path(path).iterdir()])
        with (Path(path) / file).open("rb") as f:
            sha256 = hashlib.file_digest(f, "sha256").hexdigest()
    else:
        info = HfApi().model_info(args.nla, revision=revision, files_metadata=True)
        files = {f.rfilename: f for f in info.siblings}
        file = weights_file(list(files))
        sha256 = files[file].lfs.sha256
    return {
        "nla": args.nla,
        "file": file,
        "sha256": sha256,
        "revision": revision,
        "path": path,
        "model": model,
        "blocks": str(blocks),
        "slots": len(capture.parse_blocks(blocks)),
    }


def stamp(out: Path, nla: dict, limit: int) -> None:
    """Stops a run in a folder that has the files of another run."""
    path = out / "run.json"
    now = {k: nla[k] for k in ("nla", "revision", "model", "blocks")} | {"limit": limit}
    if path.exists() and json.loads(path.read_text()) != now:
        raise SystemExit(f"{out} has another run ({path}). Use another --out.")
    path.write_text(json.dumps(now, indent=2) + "\n")


def write_rows(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def subset(items: list[dict], n: int | None) -> list[dict]:
    """The `n` items that a run judges: always the same ones, whatever the order of the file."""
    if not n:
        return items
    return sorted(items, key=lambda it: hashlib.sha256(it["id"].encode()).digest())[:n]


async def judge_all(
    prep, names: list[str], out: Path, instrument: dict, concurrency: int, batch: bool
) -> dict:
    """Judges each set. Gives what each judge cost and how often it gave no verdict."""
    judges = instrument["judges"]
    used = {}

    async def one(name: str) -> None:
        key = judges[name]
        t0 = time.time()
        path = out / "judge" / f"{name}-{key}.jsonl"
        judge = llm.Judge(JUDGES[key], path, concurrency, batch)
        await judge.recover()
        reads = verbalize.rows_of(out / "verbs" / f"{name}.jsonl")
        read = {r["id"] for r in reads}
        items = [it for it in prep.load(name) if it["id"] in read]
        items = subset(items, instrument.get("items", {}).get(name))
        ids = {it["id"] for it in items}
        reads = [r for r in reads if r["id"] in ids]
        rows = await judging.judge_set(name, judge, items, reads)
        write_rows(out / "verdicts" / f"{name}.jsonl", rows)
        spend = judge.spend + (judge.fallback.spend if judge.fallback else 0)
        used[name] = {
            "judge": JUDGES[key]["model"],
            "spendUsd": round(spend, 4),
            "verdicts": len(rows),
            "noVerdict": sum(r["verdict"] is None for r in rows),
        }
        print(
            f"judge {name}: {len(rows)} verdicts by {key}, ${spend:.2f}, {time.time() - t0:.0f} s",
            flush=True,
        )

    if batch:  # a batch is slow, so the sets do not wait for each other
        await asyncio.gather(*[one(n) for n in names])
    else:
        for name in names:
            await one(name)
    return used


def results(nla: dict, out: Path, slugs: list[str], used: dict, args) -> dict:
    evals = {}
    for slug in slugs:
        sets = scoring.EVALS[slug]
        verdicts = {n: verbalize.rows_of(out / "verdicts" / f"{n}.jsonl") for n in sets}
        evals[slug] = {
            "version": args.version,
            "metrics": {
                k: round(v, 4) for k, v in scoring.eval_metrics(slug, verdicts).items()
            },
            "interval": [round(v, 4) for v in scoring.interval(slug, verdicts)],
            "items": {n: len({r["id"] for r in v}) for n, v in verdicts.items()},
            "judges": {n: used[n] for n in sets},
        }
    patch = HERE / PINS["neuronpedia"]["patch"]
    return {
        "schema": SCHEMA,
        "runs": {
            nla["model"]: {
                "model": nla["model"],
                "tier": "smoke" if args.limit else "full",
                "partial": bool(args.limit) or set(slugs) != set(scoring.EVALS),
                "nla": {
                    k: nla[k]
                    for k in ("nla", "revision", "file", "sha256", "blocks", "slots")
                },
                "harness": {
                    "openaudit": git("rev-parse", "HEAD"),
                    "openauditDirty": bool(
                        git("status", "--porcelain", "--", str(HERE))
                    ),
                    "nlaRelease": PINS["nlaRelease"]["commit"],
                    "neuronpedia": PINS["neuronpedia"]["commit"],
                    "patchSha256": hashlib.sha256(patch.read_bytes()).hexdigest(),
                },
                "evals": evals,
                "spendUsd": round(sum(u["spendUsd"] for u in used.values()), 2),
                "date": datetime.now(UTC).strftime("%Y-%m-%d"),
            }
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument(
        "--nla", required=True, help="a Hugging Face repo, or a local folder"
    )
    ap.add_argument(
        "--revision", help="the commit of the repo (default: ours, or the latest)"
    )
    ap.add_argument(
        "--blocks", help="the blocks that the NLA reads, from 0: 24, 8-35 or 8,16,24"
    )
    ap.add_argument("--model", help="the subject model (default: Qwen/Qwen3-8B)")
    ap.add_argument("--evals", help="evals, separated by commas (default: all)")
    ap.add_argument(
        "--stages", default=",".join(STAGES), help="default: capture,read,judge"
    )
    ap.add_argument("--version", default=VERSION, choices=list(INSTRUMENTS))
    ap.add_argument("--out", type=Path)
    ap.add_argument(
        "--limit", type=int, default=0, help="items for each set (each class)"
    )
    ap.add_argument("--concurrency", type=int, default=64, help="judge calls at a time")
    ap.add_argument(
        "--batch",
        action="store_true",
        help="judge with message batches: half the price, but it can take up to 24 hours",
    )
    args = ap.parse_args()

    slugs = args.evals.split(",") if args.evals else list(scoring.EVALS)
    if unknown := set(slugs) - set(scoring.EVALS):
        raise SystemExit(
            f"no eval {unknown}. The evals are: {', '.join(scoring.EVALS)}"
        )
    stages = args.stages.split(",")
    names = [n for s in slugs for n in scoring.EVALS[s]]
    nla = resolve(args)
    prep = prepare.for_model(nla["model"])
    out = args.out or HERE / "out" / args.nla.strip("/").replace("/", "--")
    out.mkdir(parents=True, exist_ok=True)
    stamp(out, nla, args.limit)
    blocks = capture.parse_blocks(nla["blocks"])

    # The GPU stages run in their own process, so that each gives its memory back.
    child = os.environ.get("NLABENCH_STAGE")
    if child == "capture":
        return capture.capture(prep, names, blocks, out / "acts", args.limit)
    if child == "read":
        return verbalize.verbalize(
            nla["path"], nla["slots"], out / "acts", out / "verbs", names, {}
        )
    for stage in ("capture", "read"):
        if stage in stages:
            # In a container, torch starts a thread for each CPU of the host, and small CPU steps wait.
            env = {"OMP_NUM_THREADS": "4"} | os.environ | {"NLABENCH_STAGE": stage}
            subprocess.run([sys.executable, *sys.argv], env=env, check=True)
    if "judge" in stages:
        instrument = INSTRUMENTS[args.version]
        used = asyncio.run(
            judge_all(prep, names, out, instrument, args.concurrency, args.batch)
        )
        res = results(nla, out, slugs, used, args)
        (out / "results.json").write_text(json.dumps(res, indent=2) + "\n")
        for slug, e in res["runs"][nla["model"]]["evals"].items():
            print(slug, e["metrics"], "95%", e["interval"])
        print(f"{out / 'results.json'}")


if __name__ == "__main__":
    main()
