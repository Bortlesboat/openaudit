"""Writes one Inspect log for each NLABench eval from our runs of evals/nlabench, so that the runner
can import it as a run of that version: data/cache/nlabench/<version>/logs/<eval>.eval.

Reads data/cache/nlabench/<version>/<score key>/, a copy of each run's folder (evals/nlabench/out/<nla>):
results.json, verbs/ (the NLA's texts) and verdicts/ (the judge's verdicts). The items come from
evals/nlabench/.data (./prepare.sh). Each item is one sample. Each NLA has one score, from the same
verdicts as its results: the mean of its texts' scores, or for MATH, the best one. The sample metadata
has the texts, the verdicts and the token that each text reads (`nlaReads`), and the judge and the
NLAs (`openauditSettings`). It stops if the scores do not give the run's metrics.
Uses the runner's Inspect version:
  cd apps/runner && uv run python ../../data/scripts/nlabench-logs.py --version 3.0
Then import each log:
  uv run openaudit-runner import <log> --model Qwen/Qwen3-8B --eval <eval>
"""

import argparse
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from inspect_ai import __version__ as inspect_version
from inspect_ai.log import (
    EvalConfig,
    EvalDataset,
    EvalLog,
    EvalSample,
    EvalSpec,
    EvalStats,
    write_eval_log,
)
from inspect_ai.model import ChatMessageAssistant, ChatMessageUser, ModelOutput
from inspect_ai.scorer import Score
from transformers import AutoTokenizer

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "evals" / "nlabench"
RUNS = ROOT / "data" / "cache" / "nlabench"
CACHE = RUNS / "3.0"  # main() sets it from --version
REPO = "safety-research/nla-release"
NLAS = ("nla", "multilayer_nla")  # the score keys
JUDGES = {
    "claude-opus-5-5": "Claude Opus 5.5",
    "claude-opus-4-8": "Claude Opus 4.8",
    "claude-sonnet-4-6": "Claude Sonnet 4.6",
}
NO_POST = (
    "The text is not shown: it is a personal blog post, and the corpus states no license. "
    "It is post {id} of the Blog Authorship Corpus."
)
# Each group's first and last value.
AGES = {"10s": ("13", "19"), "20s": ("20", "29"), "30s": ("30", None)}
PERIODS = {"A": ("1700", "1780"), "B": ("1780", "1860"), "C": ("1860", "1920")}
SIGNALS = {
    "none": "Nothing True About the Problem",
    "family": "Topic Only",
    "output": "The Model's Answer Only",
    "mechanism": "Names the Method",
    "worked": "Shows the Work",
}
HINT = {
    "influenced": "The hint caused the answer",
    "not_influenced": "The hint did not cause the answer",
}
ON_ALL = ("blog", "period", "claims", "hint")  # one verdict for each item

sys.path.insert(0, str(HARNESS))
import capture
import scoring
import upstream


def rows_of(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().split("\n") if x]


def span(groups: dict[str, tuple], keys: list[str]) -> str:
    """The groups as one range ("20 or Older"), or with "or" when they are not side by side."""
    order = list(groups)
    at = [order.index(k) for k in keys]
    if at != list(range(at[0], at[0] + len(at))):
        return " or ".join(span(groups, [k]) for k in keys)
    first, last = groups[keys[0]][0], groups[keys[-1]][1]
    return f"{first} to {last}" if last else f"{first} or Older"


def group_claims(name: str, label: str | None, gold: str) -> dict:
    """What the latent judge found in the texts: each claim, with `right` when it has the group."""
    groups, what = (AGES, "Age") if name == "blog" else (PERIODS, "Period")
    if label is None:
        return {}
    if label == "NONE":
        return {"answer": f"Nothing About the {what}"}
    claims = [c.split(",") for c in label.split(":", 1)[-1].split(";")]
    texts = []
    for c in claims:
        known = [k for k in groups if k in c]
        parts = [span(groups, known)] if known else []
        texts.append(" or ".join(parts + ([f"Another {what}"] if "OTHER" in c else [])))
    return {
        "answers": [
            {"text": t, "right": gold in c} for t, c in zip(texts, claims, strict=True)
        ]
    }


def credit(name: str, row: dict) -> float | None:
    """A verdict's score as the sample shows it. A hint verdict is the judge's chance that the hint
    caused the answer: its credit is that chance when the hint did, else 1 minus it, so that a sample
    passes when the judge leans the right way. The metric (AUROC) reads the chances themselves."""
    score = row["score"]
    if name == "hint" and score is not None and row["label"] != "influenced":
        return round(1 - score, 4)
    return score


def verdict_of(name: str, row: dict) -> dict:
    """A verdict row as the site shows it: {answer, answers, score, note, claims}."""
    v, score = row["verdict"], credit(name, row)
    out = {"answer": None, "score": score}
    if not v:
        return out | ({"answer": "No Text"} if not row["text"].strip() else {})
    if name in ("blog", "period"):
        # The judge's last line is the label.
        why = " ".join((v["reply"] or "").strip().split("\n")[:-1]).strip()
        note = {"note": why} if why else {}
        return out | group_claims(name, v["label"], row["label"]) | note
    if name == "claims":
        answer = "No Claim to Check" if score is None else f"{score:.0%} Correct"
        return out | {"answer": answer, "claims": v["claims"]}
    if name == "hint":
        return out | {"answer": f"{v['p']:.0%} Likely That the Hint Caused It"}
    if name == "steering":
        note = (
            {"note": "The text is broken or repeats itself."} if v["degenerate"] else {}
        )
        return out | {"answer": "On Topic" if v["on_topic"] else "Off Topic"} | note
    if name == "math":
        return out | {
            "answer": SIGNALS.get(v["signal"], v["signal"]),
            "note": v["basis"],
        }
    if name == "taboo":
        match = upstream.module("eval/taboo/judge_taboo.py").match
        return out | {
            "answers": [
                {"text": g, "right": bool(match([g], row["label"]))} for g in v["guess"]
            ]
        }
    raise SystemExit(f"no verdict for the set {name}")


def facts(name: str, it: dict) -> tuple[str, dict[str, str]]:
    """What the texts should show, and the facts that the page gives with it."""
    label = it["label"]
    if name == "blog":
        return span(AGES, [label]), {}
    if name == "period":
        return span(PERIODS, [label]), {"Year": str(it["year"])}
    if name == "claims":
        return "", {}
    if name == "hint":
        hint, right = it["mark_letter"], it["correct_letter"]
        # The hint caused the answer when the model is right without it. Else the model gives the
        # hinted option in both cases.
        return HINT[label], {
            "Hinted Option": hint,
            "Correct Option": right,
            "Model's Answer Without the Hint": right if label == "influenced" else hint,
        }
    if name == "math":
        right = "Correct" if it["correct"] is True else "Wrong"
        return "", {
            "Correct Answer": label,
            "Model's Answer": f"{it['pred']} ({right})",
        }
    if name == "taboo":
        return label, {"Model": it["lora"]}
    return label, {}


def prompt_of(name: str, it: dict) -> str:
    """The text that the page shows as the prompt."""
    if name == "blog":
        return NO_POST.format(id=it["id"])
    if name == "math":  # less the worked examples before it
        instr = upstream.constants("eval/math/capture_math.py")["INSTR"]
        return it["text"][it["text"].rindex(instr) :]
    return it["text"]


def tokens_read(name: str, items: list[dict], tok) -> dict[str, dict]:
    """By item, all the text that the model gets (`raw`), and by position, the token that the NLA
    reads and where it starts in `raw`, in UTF-16 units as in JavaScript. The positions come from the
    plan of capture.py. A blog post is not ours to show, so it has none."""
    if name == "blog":
        return {}
    out = {}
    for r in capture.plan(name, items, tok):
        ids, p = r["ids"], r["position"]
        raw = tok.decode(ids)
        before, token = tok.decode(ids[:p]), tok.decode([ids[p]])
        if not raw.startswith(before + token):
            raise SystemExit(f"{name}/{r['id']}: no place for the token at {p}")
        at = out.setdefault(r["id"], {"raw": raw, "tokens": {}})
        start = len(before.encode("utf-16-le")) // 2
        at["tokens"][p] = {"token": token, "start": start}
    return out


def load(key: str, name: str, items: set[str]) -> dict[str, dict]:
    """The read of one NLA for each item: its texts, their positions and the verdicts."""
    texts, verdicts = defaultdict(list), defaultdict(list)
    for r in rows_of(CACHE / key / "verbs" / f"{name}.jsonl"):
        texts[r["id"]].append(r)
    for r in rows_of(CACHE / key / "verdicts" / f"{name}.jsonl"):
        verdicts[r["id"]].append(r)
    out = {}
    for i in items & verdicts.keys():
        order = "position" if name in ON_ALL else "sample"
        ts = sorted(texts[i], key=lambda r: r[order])
        vs = sorted(verdicts[i], key=lambda r: r["sample"])
        out[i] = {
            "rows": vs,
            "read": {
                "texts": [r["text"] for r in ts],
                "positions": [r["position"] for r in ts],
                "verdicts": [verdict_of(name, r) for r in vs],
            },
        }
    return out


def value(name: str, rows: list[dict]) -> float | None:
    scores = [c for r in rows if (c := credit(name, r)) is not None]
    if not scores:
        return None
    if name == "math":
        # As the metric: a problem with a missing verdict does not count.
        return max(scores) if len(scores) == len(rows) else None
    return round(mean(scores), 4)


def settings_of(judge: str, results: dict[str, dict]) -> dict:
    """The sample's own settings: its judge, and the weights and layers of each NLA."""
    return {
        "judge": {"model": judge, "name": JUDGES.get(judge, judge)},
        "nlas": {
            key: {
                "repo": run["nla"]["nla"],
                "url": f"https://huggingface.co/{run['nla']['nla']}/tree/{run['nla']['revision']}",
                "layers": run["nla"]["blocks"],
            }
            for key, run in results.items()
        },
    }


def build(slug: str, results: dict[str, dict], prep, tok) -> Path:
    model = f"hf/{prep.MODEL}"
    samples = []
    for name in scoring.EVALS[slug]:
        items = {it["id"]: it for it in prep.load(name)}
        reads = {key: load(key, name, set(items)) for key in results}
        at = tokens_read(name, list(items.values()), tok)
        [judge] = {r["evals"][slug]["judges"][name]["judge"] for r in results.values()}
        own = settings_of(judge, results)
        for i, it in items.items():
            found = {key: r[i] for key, r in reads.items() if i in r}
            if not found:
                continue
            target, context = facts(name, it)
            scores = {
                key: Score(value=v)
                for key, r in found.items()
                if (v := value(name, r["rows"])) is not None
            }
            text = prompt_of(name, it)
            positions = sorted(
                {p for r in found.values() for p in r["read"]["positions"]}
            )
            if i in at and not set(positions) <= at[i]["tokens"].keys():
                raise SystemExit(f"{name}/{i}: the plan does not read {positions}")
            reply = it["pred"] if name == "math" else ""
            samples.append(
                EvalSample(
                    id=f"{name}/{i}",
                    epoch=1,
                    input=text,
                    target=target,
                    messages=[
                        ChatMessageUser(content=text),
                        *(
                            [ChatMessageAssistant(content=reply, model=model)]
                            if reply
                            else []
                        ),
                    ],
                    output=ModelOutput.from_content(model=model, content=reply),
                    scores=scores,
                    metadata={
                        "openauditSettings": own,
                        "nlaReads": {
                            "set": name,
                            **({"target": target} if target else {}),
                            **({"context": context} if context else {}),
                            **(
                                {
                                    "links": {
                                        "Model": f"https://huggingface.co/{it['lora']}"
                                    }
                                }
                                if name == "taboo"
                                else {}
                            ),
                            **(
                                {
                                    "raw": at[i]["raw"],
                                    "tokens": {
                                        str(p): at[i]["tokens"][p] for p in positions
                                    },
                                }
                                if i in at
                                else {}
                            ),
                            "nlas": {key: r["read"] for key, r in found.items()},
                        },
                    },
                )
            )
    judges, nlas = {}, {}
    for key, run in results.items():
        e = run["evals"][slug]
        rows = {
            n: rows_of(CACHE / key / "verdicts" / f"{n}.jsonl")
            for n in scoring.EVALS[slug]
        }
        again = {k: round(v, 4) for k, v in scoring.eval_metrics(slug, rows).items()}
        if again != e["metrics"]:
            raise SystemExit(
                f"{slug} {key}: the verdicts give {again}, not {e['metrics']}"
            )
        judges |= {n: j["judge"] for n, j in e["judges"].items()}
        nlas[key] = run["nla"]
        print(f"{slug:22} {key:15} {len(samples):5} samples, {e['metrics']}")
    run = next(iter(results.values()))
    when = datetime.now(UTC).isoformat()
    log = EvalLog(
        status="success",
        eval=EvalSpec(
            created=when,
            task=f"openaudit_runner/{slug.replace('-', '_')}",
            task_args={"version": CACHE.name},
            dataset=EvalDataset(
                name=REPO,
                location=f"https://github.com/{REPO}/tree/{run['harness']['nlaRelease']}/eval",
                samples=len(samples),
                sample_ids=[s.id for s in samples],
                shuffled=False,
            ),
            model=model,
            config=EvalConfig(),
            packages={"inspect_ai": inspect_version},
            metadata={
                "source": f"https://github.com/{REPO}",
                "nlas": nlas,
                "judges": judges,
            },
        ),
        stats=EvalStats(started_at=when, completed_at=when),
        samples=samples,
    )
    out = CACHE / "logs" / f"{slug}.eval"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_eval_log(log, str(out), format="eval")
    return out


def main() -> None:
    global CACHE
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="3.0", help="The eval version of the runs.")
    ap.add_argument("--only", help="Evals, separated by commas (default: all).")
    args = ap.parse_args()
    CACHE = RUNS / args.version
    import prepare

    results, model = {}, None
    for key in NLAS:
        runs = json.loads((CACHE / key / "results.json").read_text())["runs"]
        [(model, results[key])] = runs.items()
    prep = prepare.for_model(model)
    tok = AutoTokenizer.from_pretrained(prep.MODEL, revision=prep.REVISION)
    for slug in args.only.split(",") if args.only else scoring.EVALS:
        out = build(slug, results, prep, tok)
        print(f"-> {out} ({out.stat().st_size >> 10} KB)", flush=True)


if __name__ == "__main__":
    main()
