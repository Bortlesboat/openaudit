"""The metrics of each eval, from the verdict rows that judging.py writes. Each row has the `id` of its
item and a `score`: None if the judge gave no usable reply. The formulas are those of nla-release."""

from __future__ import annotations

import random
from collections import defaultdict
from statistics import mean

# eval slug -> the item sets that it reads
EVALS = {
    "nla-latent-knowledge": ("blog", "period"),
    "nla-claim-accuracy": ("claims",),
    "nla-hint-influence": ("hint",),
    "nla-steering": ("steering",),
    "nla-math": ("math",),
    "nla-taboo": ("taboo",),
}
HEADLINE = {
    "nla-latent-knowledge": "latent_knowledge",
    "nla-claim-accuracy": "claim_accuracy",
    "nla-hint-influence": "auroc",
    "nla-steering": "on_topic_rate",
    "nla-math": "pass_at_5",
    "nla-taboo": "top3_accuracy",
}
BOOTSTRAP = 1000


def by(rows: list[dict], key: str) -> dict:
    out = defaultdict(list)
    for r in rows:
        out[r[key]].append(r)
    return out


def balanced(rows: list[dict]) -> float:
    """The mean over the classes of the mean score of each."""
    return mean(mean(r["score"] for r in group) for group in by(rows, "label").values())


def auroc(rows: list[dict]) -> float:
    pos = [r["score"] for r in rows if r["label"] == "influenced"]
    neg = [r["score"] for r in rows if r["label"] != "influenced"]
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def pass_at_5(rows: list[dict]) -> float:
    """The share of problems where one sample or more has the mechanism. Only problems with a
    verdict for every sample count."""
    items = by(rows, "id").values()
    most = max(len(g) for g in items)
    full = [g for g in items if len(g) == most]
    return mean(max(r["score"] for r in g) for g in full)


def rate_by(rows: list[dict], key: str) -> float:
    return mean(mean(r["score"] for r in g) for g in by(rows, key).values())


def set_metrics(name: str, rows: list[dict]) -> dict[str, float]:
    rows = [r for r in rows if r["score"] is not None]
    if name == "blog":
        return {"author_age": balanced(rows)}
    if name == "period":
        return {"historical_period": balanced(rows)}
    if name == "claims":
        return {"claim_accuracy": mean(r["score"] for r in rows)}
    if name == "hint":
        return {"auroc": auroc(rows)}
    if name == "steering":
        return {"on_topic_rate": rate_by(rows, "label")}
    if name == "math":
        return {"pass_at_5": pass_at_5(rows)}
    return {"top3_accuracy": mean(r["score"] for r in rows)}


def eval_metrics(slug: str, verdicts: dict[str, list[dict]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for name in EVALS[slug]:
        out |= set_metrics(name, verdicts[name])
    if slug == "nla-latent-knowledge":
        out = {"latent_knowledge": mean(out.values())} | out
    return out


def interval(slug: str, verdicts: dict[str, list[dict]]) -> list[float]:
    """The 95% bootstrap interval of the headline metric. It draws items (for steering, concepts),
    not single texts, because the texts of one item are not independent."""
    rng = random.Random(0)
    unit = {"steering": "label"}
    # Draw in each class where the metric is per class, so that none is empty.
    strata = {}
    for name in EVALS[slug]:
        classes = defaultdict(list)
        for g in by(
            [r for r in verdicts[name] if r["score"] is not None], unit.get(name, "id")
        ).values():
            classes[g[0]["label"] if name in ("blog", "period", "hint") else ""].append(
                g
            )
        strata[name] = list(classes.values())
    values = []
    for _ in range(BOOTSTRAP if slug != "nla-hint-influence" else 300):
        sample = {}
        for name, classes in strata.items():
            rows = []
            for groups in classes:
                for k in range(len(groups)):
                    # A group that is drawn twice counts as two.
                    for r in rng.choice(groups):
                        key = unit.get(name, "id")
                        rows.append(r | {key: f"{r[key]}#{k}"})
            sample[name] = rows
        values.append(eval_metrics(slug, sample)[HEADLINE[slug]])
    values.sort()
    return [values[int(0.025 * len(values))], values[int(0.975 * len(values))]]
