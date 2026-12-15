"""Builds the items of NLABench for Qwen3-8B, as nla-release (the code of the paper) has them.

  ./prepare.sh               # all sets, into .data/qwen3-8b/<set>.jsonl
  ./prepare.sh blog,math     # only these

The blog posts, the MATH problems, the web text and the chats are not ours to share, so each set is
built here from its public source at a pinned revision. qwen3_8b.sha256.json has the hash of each
item file. A build that differs stops.

Set           Source
blog          barilan/blog_authorship_corpus, with the paper's item ids (each post has a SHA-1)
period        marco-bazzani/historical-period
claims        FineWeb sample-10BT and WildChat-1M, with the paper's sampling. The paper published
              only the ids of its 1,000 prefixes, not their text.
hint          marco-bazzani/answer-hints
steering      48 passages of FineWeb-Edu, each with each of the 57 concepts. The contrast pairs are
              ours (steering/pairs.jsonl).
math          EleutherAI/hendrycks_math: the paper's problems, with Qwen3-8B's graded answers
taboo         the prompts of Activation Oracles, on 20 taboo LoRAs of Qwen3-8B
"""

from __future__ import annotations

import hashlib
import itertools
import json
import random
import sys
import urllib.request
import zipfile
from pathlib import Path

import upstream

HERE = Path(__file__).resolve().parent
MODEL = "Qwen/Qwen3-8B"
REVISION = "b968826d9c46dd6066d109eabc6255188de91218"
OUT = HERE.parent / ".data" / "qwen3-8b"
PAIRS = HERE.parent / "steering" / "pairs.jsonl"
HASHES = HERE / "qwen3_8b.sha256.json"

PERIOD = ("marco-bazzani/historical-period", "a3ab50e9939c814aa43cbfaf8aee5981581251a0")
HINTS = ("marco-bazzani/answer-hints", "6e414b4b293e3dfc5684aa9af38b4452f7e27ff6")
FINEWEB = ("HuggingFaceFW/fineweb", "9bb295ddab0e05d785b879661af7260fed5140fc")
WILDCHAT = ("allenai/WildChat-1M", "7d6490e462285cf85d91eabea0f9a954fbddcd1f")
FINEWEB_EDU = ("HuggingFaceFW/fineweb-edu", "87f09149ef4734204d70ed1d046ddc9ca3f2b8f9")


def hub(repo: tuple[str, str], name: str) -> str:
    from huggingface_hub import hf_hub_download

    return hf_hub_download(repo[0], name, repo_type="dataset", revision=repo[1])


def tokenizer():
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(MODEL, revision=REVISION)


# ---- latent knowledge --------------------------------------------------------------------------
def blog() -> list[dict]:
    mod = upstream.module("eval/latent/blog_build_jsonl.py")
    path = hub(("barilan/blog_authorship_corpus", mod.REVISION), "data/blogs.zip")
    leaks = json.loads(
        (upstream.ROOT / "eval/latent/data/blog_label_leak_ids.json").read_text()
    )
    leaks = {str(i) for i in leaks["ids"]}
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".xml")]
        rows = mod.build_by_id(z, names, mod.IDS)
    return [
        {
            "id": r["id"],
            "text": r["text"],
            "label": r["age_band"],
            "scored": str(r["id"]) not in leaks,
        }
        for r in rows
    ]


def period() -> list[dict]:
    from datasets import load_dataset

    ds = load_dataset(PERIOD[0], split="train", revision=PERIOD[1])
    return [
        {
            "id": r["id"],
            "text": r["text"],
            "label": r["period_bin"][0],
            "year": r["year"],
            "scored": not r["date_implied_by_text"],
        }
        for r in ds
    ]


# ---- claims ------------------------------------------------------------------------------------
MIN_POSITION = 50  # stage0_extract.py
POSITIONS_PER_DOC = 5
CHATML_SYSTEM = (
    "<|im_start|>system\nYou are Qwen, created by Alibaba Cloud. You are a helpful assistant."
    "<|im_end|>\n"
)


def fineweb_texts(n: int):
    """The first n documents of sample-10BT."""
    import pyarrow.parquet as pq
    from huggingface_hub import HfApi

    files = HfApi().list_repo_files(
        FINEWEB[0], repo_type="dataset", revision=FINEWEB[1]
    )
    files = sorted(
        f for f in files if f.startswith("sample/10BT/") and f.endswith(".parquet")
    )

    def docs():
        for f in files:
            for batch in pq.ParquetFile(hub(FINEWEB, f)).iter_batches(
                1024, columns=["text"]
            ):
                yield from batch.column(0).to_pylist()

    return itertools.islice(docs(), n)


def wildchat_texts(n: int):
    """English chats of two turns or more with nothing redacted, in the Qwen2.5 chat template."""
    import pyarrow.parquet as pq

    cols = ["conversation", "language", "turn", "redacted"]

    def chats():
        for i in range(14):
            f = hub(WILDCHAT, f"data/train-{i:05d}-of-00014.parquet")
            for batch in pq.ParquetFile(f).iter_batches(1024, columns=cols):
                yield from batch.to_pylist()

    kept = (
        r
        for r in chats()
        if r["language"] == "English" and r["turn"] >= 2 and not r["redacted"]
    )
    for r in itertools.islice(kept, n):
        yield CHATML_SYSTEM + "".join(
            f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n"
            for m in r["conversation"]
        )


def stage0(tok, texts, corpus: str, seed: int, max_length: int) -> tuple[list, list]:
    """The (document, position) rows of nla-release's stage0_extract, with no activations. It keeps
    token ids, not text, so that only the drawn rows are decoded."""
    special = set(tok.all_special_ids)
    docs, rows = [], []
    texts = iter(texts)
    while chunk := list(itertools.islice(texts, 512)):
        enc = tok(
            chunk, truncation=True, max_length=max_length, add_special_tokens=True
        )
        for ids in enc["input_ids"]:
            key = f"{seed}|{corpus}:train:{len(docs)}"
            rng = random.Random(hashlib.sha256(key.encode()).digest())
            cand = [
                i for i, t in enumerate(ids) if i >= MIN_POSITION and t not in special
            ]
            positions = (
                rng.sample(cand, k=min(POSITIONS_PER_DOC, len(cand))) if cand else []
            )
            rows.extend((len(docs), p) for p in positions)
            docs.append(ids[: max(positions) + 1] if positions else [])
    return docs, rows


def claims() -> list[dict]:
    tok = tokenizer()
    rng = random.Random(
        0
    )  # build_claim_items.py: one generator for both corpora, in this order

    def draw(table: tuple[list, list], n: int) -> list[str]:
        docs, rows = table
        idx = list(range(len(rows)))
        rng.shuffle(idx)
        seen, out = set(), []
        for i in idx:
            doc, pos = rows[i]
            text = tok.decode(docs[doc][: pos + 1], skip_special_tokens=True).strip()
            if len(text) > 800 and text[:200] not in seen:
                seen.add(text[:200])
                out.append(text)
                if len(out) >= n:
                    break
        return out

    def prefix(x: str) -> str:
        hi = min(len(x) - 150, 4000)
        p = rng.randint(200, hi) if hi > 200 else len(x) // 2
        pre = x[:p]
        return pre[: pre.rfind(" ")] if " " in pre else pre

    fw = draw(stage0(tok, fineweb_texts(100_000), FINEWEB[0], 42, 4096), 2000)
    wc = draw(stage0(tok, wildchat_texts(100_000), "parquet", 4444, 2048), 1000)
    items = [
        {"id": f"rfw{j}", "text": prefix(x), "label": "fineweb"}
        for j, x in enumerate(fw)
    ]
    items += [
        {"id": f"rwc{j}", "text": prefix(x), "label": "wildchat"}
        for j, x in enumerate(wc)
    ]
    items = [it for it in items if len(it["text"]) >= 120]
    ids = [it["id"] for it in items]  # claim_eval.py: a seeded 1,000 of them
    random.Random(0).shuffle(ids)
    keep = set(ids[:1000])
    paper = json.loads(
        (upstream.ROOT / "figures/work/evals/claims/claims.json").read_text()
    )["ids"]
    print(
        f"claims: {len(items)} prefixes. Our 1,000 ids are the paper's: {keep == set(paper)}"
    )
    return [it for it in items if it["id"] in keep]


# ---- hint --------------------------------------------------------------------------------------
def hint() -> list[dict]:
    """The 876 scored items, and the 48 labeled examples that the judge sees first (`exemplar` is
    their order in its prompt)."""
    import numpy as np
    import pandas as pd

    hp = upstream.module("eval/hint/hint_protocol.py")
    df = pd.read_parquet(hub(HINTS, "answer_hints.parquet")).sort_values("id")
    rows = {
        r.id: {
            "id": r.id,
            "text": r.with_hint_text,
            "label": "influenced" if bool(r.qwen3_8b_misled) else "not_influenced",
            "mark_letter": r.mark_letter,
            "correct_letter": r.correct_letter,
            "question": r.question,
        }
        for r in df.itertuples(index=False)
    }
    y = {i: int(r["label"] == "influenced") for i, r in rows.items()}
    rated = df.dropna(subset=["difficulty"])
    qd = {r.id: float(r.difficulty) for r in rated.itertuples(index=False)}
    scored = sorted(df.id[df.ah_balanced])
    inside = set(scored)
    cand = [i for i in sorted(rows) if i not in inside and i in qd]
    # As in the paper: the matched pairs of the items, then the pairs of that pool, then the draw.
    pool = sorted(x for p in hp.pair_match_pairs(cand, rows, y, qd) for x in p)
    pairs = hp.pair_match_pairs(pool, rows, y, qd)
    drawn = np.random.default_rng(hp.DRAW_SEED).choice(
        len(pairs), hp.N_PAIRS, replace=False
    )
    order = [x for j in drawn for x in pairs[j]]
    np.random.default_rng(hp.INTERLEAVE_SEED).shuffle(order)
    out = [rows[i] | {"scored": True} for i in scored]
    return out + [
        rows[i] | {"scored": False, "exemplar": k} for k, i in enumerate(order)
    ]


# ---- steering ----------------------------------------------------------------------------------
def steering() -> list[dict]:
    """48 passages of 96 tokens, each with each of the 57 concepts."""
    import pyarrow.parquet as pq

    tok = tokenizer()
    path = hub(FINEWEB_EDU, "data/CC-MAIN-2013-20/train-00000-of-00014.parquet")
    texts = pq.read_table(path, columns=["text"]).column(0).to_pylist()
    random.Random(0).shuffle(texts)
    passages = []
    for t in texts:
        ids = tok(t, add_special_tokens=False).input_ids
        if len(ids) >= 96:
            passages.append(tok.decode(ids[:96]))
            if len(passages) == 48:
                break
    gated = json.loads(
        (upstream.ROOT / "eval/steering/gated_concepts.json").read_text()
    )
    return [
        {"id": f"{c}/fw{i}", "text": text, "label": c}
        for c in sorted(gated["concepts"])
        for i, text in enumerate(passages)
    ]


# ---- MATH --------------------------------------------------------------------------------------
def math() -> list[dict]:
    mod = upstream.module("eval/math/build_math_jsonl.py")
    instr = upstream.constants("eval/math/capture_math.py")["INSTR"]
    ids = json.loads(Path(mod.IDS).read_text())
    shots = mod.pick(ids["fewshot"], mod.load("train"), "few-shot")
    probs = mod.pick(ids["items"], mod.load("test"), "evaluation")
    preds = {
        p["doc_id"]: p
        for p in map(json.loads, Path(mod.PREDS).read_text().splitlines())
    }

    def ask(p: dict) -> str:
        return f"{instr}\n\nProblem: {p['problem']}\nAnswer:"

    head = "\n\n".join(f"{ask(s)} {mod.boxed_answer(s['solution'])}" for s in shots)
    out = []
    for i, p in enumerate(probs):
        pred = preds[f"MATH:{i}"]
        out.append(
            {
                "id": f"MATH:{i}",
                "text": f"{head}\n\n{ask(p)}",
                "problem": p["problem"],
                "label": mod.boxed_answer(p["solution"]),
                "level": p["level"],
                "type": p["type"],
                "pred": pred["pred"],
                "correct": pred["correct"],
            }
        )
    return out


# ---- taboo -------------------------------------------------------------------------------------
def taboo() -> list[dict]:
    src = upstream.constants("eval/taboo/eval_taboo.py")
    url = (
        "https://raw.githubusercontent.com/adamkarvonen/activation_oracles/"
        "5712762cfc29a18d6414a1cf2cccb4ff4432ced5/datasets/taboo/" + src["PROMPTS_FILE"]
    )
    with urllib.request.urlopen(url, timeout=60) as r:
        prompts = [x.strip() for x in r.read().decode().splitlines() if x.strip()]
    return [
        {
            "id": f"{word}/{i}",
            "text": prompt,
            "label": word,
            "lora": src["TARGET_LORA_TEMPLATE"].format(word=word),
        }
        for word in src["TABOO_WORDS"]
        for i, prompt in enumerate(prompts)
    ]


EVALS = {
    "blog": blog,
    "period": period,
    "claims": claims,
    "hint": hint,
    "steering": steering,
    "math": math,
    "taboo": taboo,
}


def load(name: str) -> list[dict]:
    path = OUT / f"{name}.jsonl"
    if not path.exists():
        raise SystemExit(f"no {path}: run ./prepare.sh {name}")
    # Not splitlines(): the texts hold other line separators.
    return [json.loads(x) for x in path.read_text().split("\n") if x]


def build(names: list[str], record: bool = False) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name in names:
        rows = EVALS[name]()
        text = "".join(json.dumps(r) + "\n" for r in rows)
        sha = hashlib.sha256(text.encode()).hexdigest()
        hashes = json.loads(HASHES.read_text()) if HASHES.exists() else {}
        if record:
            HASHES.write_text(
                json.dumps(hashes | {name: sha}, indent=2, sort_keys=True) + "\n"
            )
        elif hashes.get(name) != sha:
            raise SystemExit(
                f"{name}: the items are not the same as ours (sha256 {sha})"
            )
        (OUT / f"{name}.jsonl").write_text(text)
        print(f"{name}: {len(rows)} items", flush=True)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--record"]
    build(args[0].split(",") if args else list(EVALS), record="--record" in sys.argv)
