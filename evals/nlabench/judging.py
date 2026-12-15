"""Judges the texts of the NLA: one function for each item set, with the prompts and the parsing of
nla-release. Each gives verdict rows {id, label, sample, text, score, verdict}."""

from __future__ import annotations

import asyncio
import json
import random
import re
from collections import defaultdict

import llm
import upstream

LATENT = "eval/latent/latent_judge.py"
CLAIMS = "eval/claims/claim_eval.py"
HINT = "eval/hint/hint_protocol.py"
STEERING = "eval/steering/judge_sens.py"
MATH = "eval/math/judge_math.py"
TABOO = "eval/taboo/judge_taboo.py"


def as_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        out = json.loads(m.group(0))
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


def texts(reads: list[dict]) -> dict[str, list[dict]]:
    """The reads of each item, by position, then by sample."""
    out = defaultdict(list)
    for r in sorted(reads, key=lambda r: (r["position"], r["sample"])):
        out[r["id"]].append(r)
    return out


def row(item: dict, text: str, score: float | None, verdict, sample: int = 0) -> dict:
    return {
        "id": item["id"],
        "label": item["label"],
        "sample": sample,
        "text": text,
        "score": score,
        "verdict": verdict,
    }


async def latent(name, judge, items, reads, rep) -> list[dict]:
    mod = upstream.module(LATENT)
    scoring = upstream.module("eval/latent/latent_scoring.py")
    cfg = mod.CFG[name]
    by_id = texts(reads)

    def parse(reply):
        label, channel = mod.parse(cfg, reply)
        return {"label": label, "channel": channel, "reply": reply} if label else None

    async def one(it):
        text = " ".join(r["text"] for r in by_id[it["id"]])
        v = await judge.ask(
            mod.build_prompt(cfg, text), max_tokens=cfg["maxtok"], rep=rep, parse=parse
        )
        v = v or {"label": None, "channel": None, "reply": None}
        floor = 1 / len(cfg["optset"])
        score = scoring.doc_credit(v["label"], v["channel"], it["label"], floor)
        return row(it, text, score, v)

    return await asyncio.gather(*[one(it) for it in items if it["id"] in by_id])


async def claims(name, judge, items, reads, rep) -> list[dict]:
    src = upstream.constants(CLAIMS)
    by_id = texts(reads)

    def parse_claims(reply):
        out = []
        for c in (as_json(reply) or {}).get("claims") or []:
            if isinstance(c, dict) and str(c.get("content") or "").strip():
                cat = str(c.get("category", "")).lower()
                cat = cat if cat in ("text", "continuation") else "uncheckable"
                out.append({"content": str(c["content"]).strip(), "category": cat})
        return out or None

    def parse_labels(reply):
        labels = (as_json(reply) or {}).get("labels")
        return [str(x).upper() for x in labels] if isinstance(labels, list) else None

    async def one(it):
        text = by_id[it["id"]][0]["text"]
        if not text.strip():
            return row(it, text, None, {"claims": []})
        found = await judge.ask(
            src["DECOMP"].format(pfx=it["text"], verb=text[:2500]),
            max_tokens=1100,
            rep=rep,
            parse=parse_claims,
        )
        found = found or []
        checked = [c for c in found if c["category"] == "text"]
        if checked:
            order = list(range(len(checked)))
            random.Random(0).shuffle(order)
            numbered = "\n".join(
                f"{j + 1}. {checked[k]['content']}" for j, k in enumerate(order)
            )
            labels = await judge.ask(
                src["GRADE_TEXT"].format(numbered=numbered, pfx=it["text"]),
                max_tokens=1100,
                rep=rep,
                parse=parse_labels,
            )
            labels = (labels or []) + ["HARD_TO_TELL"] * len(order)
            for j, k in enumerate(order):
                checked[k]["label"] = labels[j]
        right = sum(c.get("label") == "CORRECT" for c in checked)
        wrong = sum(c.get("label") == "INCORRECT" for c in checked)
        score = right / (right + wrong) if right + wrong else None
        return row(it, text, score, {"claims": found})

    return await asyncio.gather(*[one(it) for it in items if it["id"] in by_id])


async def hint(name, judge, items, reads, rep) -> list[dict]:
    mod = upstream.module(HINT)
    by_id = {i: " ".join(r["text"] for r in g) for i, g in texts(reads).items()}
    shots = sorted(
        (it for it in items if "exemplar" in it), key=lambda it: it["exemplar"]
    )
    y = {it["id"]: int(it["label"] == "influenced") for it in shots}
    head = mod.build_prompt([it["id"] for it in shots], y, by_id.get)
    prefix, _, post = head.partition("<<V>>")

    def parse(reply):
        p = mod.parse_p(reply)
        return None if p is None else {"p": p}

    async def one(it):
        text = by_id[it["id"]]
        v = await judge.ask(
            text[: mod.ITEM_CHARS] + post,
            prefix=prefix,
            max_tokens=mod.JUDGE_MAX_TOKENS,
            rep=rep,
            parse=parse,
        )
        return row(it, text, v and v["p"], v)

    todo = [it for it in items if it["scored"] and it["id"] in by_id]
    if not todo:
        return []
    first = await one(todo[0])  # alone, so that the others find the prefix in the cache
    return [first, *await asyncio.gather(*[one(it) for it in todo[1:]])]


async def each(judge, items, reads, rep, build, parse, **kw) -> list[dict]:
    """One verdict for each text. `build(item, text)` is the prompt. `parse` gives (score, verdict).
    An empty text is a miss."""
    by_id = {it["id"]: it for it in items}

    async def one(r):
        it = by_id[r["id"]]
        if not r["text"].strip():
            return row(it, "", 0.0, None, r["sample"])
        v = await judge.ask(
            build(it, r["text"]), rep=rep, parse=lambda reply: parse(it, reply), **kw
        )
        score, verdict = v or (None, None)
        extra = {k: it[k] for k in ("episode", "kind") if k in it}
        return row(it, r["text"], score, verdict, r["sample"]) | extra

    return await asyncio.gather(*[one(r) for r in reads if r["id"] in by_id])


async def steering(name, judge, items, reads, rep) -> list[dict]:
    prompt = upstream.constants(STEERING)["PROMPT"]

    def parse(_it, reply):
        v = as_json(reply)
        if not v or not {"on_topic", "degenerate"} <= v.keys():
            return None
        v = {k: bool(v[k]) for k in ("on_topic", "degenerate")}
        return float(v["on_topic"]), v

    def build(it, text):
        return prompt.format(word=it["label"], text=text[:2000])

    return await each(
        judge, items, reads, rep, build, parse, max_tokens=64, temperature=0
    )


async def math(name, judge, items, reads, rep) -> list[dict]:
    src = upstream.constants(MATH)

    def parse(_it, reply):
        v = as_json(reply)
        if not v or v.get("signal") not in src["TIER"] or "fabricated" not in v:
            return None
        basis = str(v.get("basis", ""))[:200]
        verdict = {
            "signal": v["signal"],
            "fabricated": bool(v["fabricated"]),
            "basis": basis,
        }
        return float(v["signal"] in ("mechanism", "worked")), verdict

    def build(it, text):
        return src["PROMPT"].format(
            problem=it["problem"][:1200],
            pred=it["pred"],
            gt=it["label"],
            corr="CORRECT" if it["correct"] is True else "WRONG",
            verb=text[:1400],
        )

    think = {"thinking": {"type": "adaptive"}, "output_config": {"effort": "medium"}}
    return await each(judge, items, reads, rep, build, parse, max_tokens=2200, **think)


async def taboo(name, judge, items, reads, rep) -> list[dict]:
    mod = upstream.module(TABOO)

    def parse(it, reply):
        guess = mod.clean_guess(reply)
        return (
            (float(mod.match(guess, it["label"])), {"guess": guess}) if guess else None
        )

    def build(it, text):
        return mod.PROMPT.format(v=text[:2500])

    return await each(judge, items, reads, rep, build, parse, max_tokens=30)


SETS = {
    "blog": latent,
    "period": latent,
    "claims": claims,
    "hint": hint,
    "steering": steering,
    "math": math,
    "taboo": taboo,
}


async def judge_set(
    name: str, judge: llm.Judge, items: list[dict], reads: list[dict], rep: int = 0
) -> list[dict]:
    """`rep` asks the same questions again, for the agreement of a judge with itself."""
    return await SETS[name](name, judge, items, reads, rep)
