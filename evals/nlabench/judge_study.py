"""Compares judges on the same texts of one run, to choose the judge of each set (judges.json has the
judges, instruments.json the choice).

  python judge_study.py --run out/<nla> --judges opus-4.8,sonnet-5.5,gpt-6-luna [--sets blog,math]

The reference judge (--reference) judges each text twice: its agreement with itself is the most that
another judge can reach. Writes study/<set>-<reference>.json: the verdicts of each judge, and for each
judge its agreement with the reference, Cohen's kappa, the metric that it gives and its price for the
sample.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
from pathlib import Path
from statistics import mean

import judging
import llm
import prepare
import scoring
import verbalize
from run import JUDGES

ITEMS = {"math": 400}
SIZE = 200


def sample(
    name: str, items: list[dict], reads: list[dict], size: int
) -> tuple[list, list]:
    """A seeded sample: whole items for the sets with one verdict for each item, else single texts."""
    rng = random.Random(1)
    if name in ("blog", "period", "claims", "hint"):
        have = {r["id"] for r in reads}
        ids = [it["id"] for it in items if it.get("scored", True) and it["id"] in have]
        keep = set(rng.sample(ids, min(size, len(ids))))
        items = [it for it in items if it["id"] in keep or "exemplar" in it]
        keep |= {it["id"] for it in items}
        return items, [r for r in reads if r["id"] in keep]
    return items, rng.sample(reads, min(size, len(reads)))


def outcome(name: str, row: dict):
    """What must be the same for two judges to agree."""
    if name in ("blog", "period"):
        return (row["verdict"] or {}).get("label")
    return row["score"]


def compare(name: str, a: list[dict], b: list[dict]) -> dict:
    key = {(r["id"], r["sample"], r["text"]): r for r in b}
    pairs = [(r, key[(r["id"], r["sample"], r["text"])]) for r in a]
    pairs = [(x, y) for x, y in pairs if x["verdict"] and y["verdict"]]
    if name in ("claims", "hint"):  # a number, not a class
        pairs = [(x, y) for x, y in pairs if None not in (x["score"], y["score"])]
        diff = [abs(x["score"] - y["score"]) for x, y in pairs]
        return {"n": len(pairs), "agreement": 1 - mean(diff), "kappa": None}
    same = [outcome(name, x) == outcome(name, y) for x, y in pairs]
    xs = [outcome(name, x) for x, _ in pairs]
    ys = [outcome(name, y) for _, y in pairs]
    chance = sum(xs.count(v) / len(xs) * ys.count(v) / len(ys) for v in set(xs))
    kappa = (mean(same) - chance) / (1 - chance) if chance < 1 else 1.0
    return {"n": len(pairs), "agreement": mean(same), "kappa": kappa}


def metric(name: str, rows: list[dict]) -> float:
    rows = [r for r in rows if r["score"] is not None]
    if name in ("blog", "period"):
        return scoring.balanced(rows)
    return scoring.auroc(rows) if name == "hint" else mean(r["score"] for r in rows)


async def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--sets", default=",".join(judging.SETS))
    ap.add_argument("--judges", default="opus-4.8,sonnet-5.5,gpt-6-luna")
    ap.add_argument("--reference", default="opus-5.5", choices=list(JUDGES))
    ap.add_argument("--model", default="Qwen/Qwen3-8B")
    args = ap.parse_args()
    prep = prepare.for_model(args.model)
    for name in args.sets.split(","):
        items = prep.load(name)
        reads = verbalize.rows_of(args.run / "verbs" / f"{name}.jsonl")
        items, reads = sample(name, items, reads, ITEMS.get(name, SIZE))
        ref = args.reference
        out = {"set": name, "reference": ref, "judges": {}}
        verdicts = {}
        for label, judge_name, rep in [
            (ref, ref, 0),
            (f"{ref} again", ref, 1),
            *[(j, j, 0) for j in args.judges.split(",")],
        ]:
            path = (
                args.run / "study" / "calls" / f"{name}-{label.replace(' ', '-')}.jsonl"
            )
            judge = llm.Judge(JUDGES[judge_name], path, 48)
            rows = await judging.judge_set(name, judge, items, reads, rep)
            verdicts[label] = rows
            spend = judge.spend + (judge.fallback.spend if judge.fallback else 0)
            out["judges"][label] = compare(name, verdicts[ref], rows) | {
                "metric": metric(name, rows),
                "noVerdict": sum(not r["verdict"] for r in rows),
                "refusals": judge.refusals,
                "spendUsd": spend,
            }
            d = out["judges"][label]
            kappa = "" if d["kappa"] is None else f"{d['kappa']:.3f}"
            print(
                f"{name:12} {label:18} n={d['n']:3} agreement={d['agreement']:.3f} kappa={kappa:5} "
                f"metric={d['metric']:.3f} none={d['noVerdict']} refused={d['refusals']} "
                f"${spend:.2f}",
                flush=True,
            )
        out["verdicts"] = verdicts
        (args.run / "study" / f"{name}-{ref}.json").write_text(json.dumps(out) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
