"""Runs the subject model on the items of each set and keeps the activations that the NLA reads: the
raw output of each of its blocks, at the read positions of nla-release. The files are
acts/<set>.npy ([reads, blocks, d_model], fp16) and acts/<set>.jsonl (the item and the position of
each read).
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

import numpy as np

MARK = "■"
HINT_MAX_TOKENS = 10240
STEER_BLOCK = 12
STEER_ALPHA = 1.0
MATH_BATCH = 4


def parse_blocks(text: str) -> list[int]:
    """`24`, `8-35` or `8,16,24`."""
    out: list[int] = []
    for part in str(text).split(","):
        a, _, b = part.partition("-")
        out.extend(range(int(a), int(b or a) + 1))
    if out != sorted(set(out)):
        raise SystemExit(f"blocks must go up, with no repeats: {text}")
    return out


def plan(name: str, items: list[dict], tok) -> list[dict]:
    """The reads of a set: {id, position, ids}. `ids` are the tokens that the model gets. The random
    positions come from one generator in file order, so unscored items also draw."""
    rng = random.Random(0)
    out = []
    for it in items:
        if name == "taboo":
            msgs = [{"role": "user", "content": it["text"]}]
            text = tok.apply_chat_template(
                msgs, tokenize=False, add_generation_prompt=True
            )
            ids = tok(text, add_special_tokens=False).input_ids
            positions = [len(ids) - 3]  # the <|im_start|> of the reply
        elif name == "hint":
            enc = tok(it["text"], return_offsets_mapping=True)
            mark = it["text"].rfind(MARK)
            at = next(
                i for i, (a, b) in enumerate(enc["offset_mapping"]) if a <= mark < b
            )
            drop = max(0, len(enc["input_ids"]) - HINT_MAX_TOKENS)
            ids, positions = enc["input_ids"][drop:], [at - drop]
        elif name == "blog":
            ids = tok(it["text"]).input_ids[:1024]
            cand = range(min(32, max(0, len(ids) - 1)), len(ids))
            positions = sorted(rng.sample(list(cand), min(8, len(cand))))
        elif name == "period":
            ids = tok(it["text"]).input_ids[:2100]
            cand = range(max(32, len(ids) - 512), len(ids))
            positions = (
                sorted(rng.sample(list(cand), min(4, len(cand))))
                if cand
                else [len(ids) - 1]
            )
        elif name == "math":
            ids = tok(it["text"]).input_ids[-4096:]
            positions = [len(ids) - 1]
        else:  # claims, steering: the last token
            ids = tok(it["text"]).input_ids[:2048]
            positions = [len(ids) - 1]
        if name in ("blog", "period") and not it["scored"]:
            continue
        out.extend({"id": it["id"], "position": p, "ids": ids} for p in positions)
    return out


class Subject:
    """The subject model, with a hook on the output of each block that the NLA reads."""

    def __init__(self, model: str, revision: str, blocks: list[int]) -> None:
        import torch
        from transformers import AutoModelForCausalLM

        self.torch = torch
        self.name, self.revision, self.blocks = model, revision, blocks
        self.model = (
            AutoModelForCausalLM.from_pretrained(
                model, revision=revision, dtype=torch.bfloat16
            )
            .to("cuda")
            .eval()
        )
        self.d_model = self.model.config.hidden_size
        self.steer = None  # the vector to add to the output of STEER_BLOCK
        self.out: dict[int, object] = {}
        self.hooks: list = []
        self.hook(self.model.model.layers)

    def hook(self, layers) -> None:
        for h in self.hooks:
            h.remove()

        def steer(_m, _i, out):
            if self.steer is None:
                return out
            h = out[0] if isinstance(out, tuple) else out
            h = (h.float() + self.steer).to(h.dtype)
            return (h, *out[1:]) if isinstance(out, tuple) else h

        def keep(block):
            def fn(_m, _i, out):
                self.out[block] = out[0] if isinstance(out, tuple) else out

            return fn

        self.hooks = [layers[STEER_BLOCK].register_forward_hook(steer)]
        self.hooks += [layers[b].register_forward_hook(keep(b)) for b in self.blocks]

    def run(self, batch: list[list[int]]) -> None:
        """One forward pass. A batch is padded on the left, as in nla-release."""
        torch = self.torch
        n = max(map(len, batch))
        ids = torch.zeros((len(batch), n), dtype=torch.long)
        mask = torch.zeros_like(ids)
        for i, row in enumerate(batch):
            ids[i, n - len(row) :] = torch.tensor(row)
            mask[i, n - len(row) :] = 1
        self.out.clear()
        with torch.no_grad():
            # The base model: the logits are not used.
            self.model.model(
                input_ids=ids.to("cuda"),
                attention_mask=mask.to("cuda") if len(batch) > 1 else None,
                use_cache=False,
            )

    def stack(self, row: int, position: int) -> np.ndarray:
        """[blocks, d_model] at a position (from the right for a padded batch)."""
        t = self.torch
        v = (
            t.stack([self.out[b][row, position].float() for b in self.blocks])
            .cpu()
            .numpy()
        )
        return v.astype(np.float16)


def concept_vectors(subject: Subject, tok, pairs_path: Path) -> dict[str, object]:
    """What to add to the output of STEER_BLOCK for each concept: the unit mean difference of its
    contrast pairs, times the median activation norm of all passages (extract_pairs.py)."""
    torch = subject.torch
    blocks = subject.blocks
    subject.blocks = [STEER_BLOCK]
    subject.hook(subject.model.model.layers)
    diffs: dict[str, list] = {}
    norms = []
    for line in pairs_path.read_text().split("\n"):
        if not line:
            continue
        r = json.loads(line)
        means = []
        for text in (r["p1"], r["p2"]):
            subject.run([tok(text).input_ids])
            h = subject.out[STEER_BLOCK][
                0, 1:
            ].float()  # no position 0: an attention sink
            means.append(h.mean(0))
            norms.append(h.norm(dim=-1))
        diffs.setdefault(r["concept"], []).append(means[0] - means[1])
    median = torch.cat(norms).median()
    subject.blocks = blocks
    subject.hook(subject.model.model.layers)
    print(
        f"steering: median norm {float(median):.1f} at block {STEER_BLOCK}", flush=True
    )
    return {
        c: torch.nn.functional.normalize(torch.stack(v).mean(0), dim=-1)
        * median
        * STEER_ALPHA
        for c, v in diffs.items()
    }


def done(out: Path, name: str, blocks: list[int]) -> bool:
    meta = out / f"{name}.json"
    return meta.exists() and json.loads(meta.read_text())["blocks"] == blocks


def capture(
    prep, names: list[str], blocks: list[int], out: Path, limit: int = 0
) -> None:
    from transformers import AutoTokenizer

    out.mkdir(parents=True, exist_ok=True)
    names = [n for n in names if not done(out, n, blocks)]
    if not names:
        return
    tok = AutoTokenizer.from_pretrained(prep.MODEL, revision=prep.REVISION)
    subject = Subject(prep.MODEL, prep.REVISION, blocks)
    for name in names:
        t0 = time.time()
        items = prep.load(name)
        reads = plan(name, items, tok)
        if limit:
            reads = limit_reads(name, items, reads, limit)
        by_id = {it["id"]: it for it in items}
        acts = np.lib.format.open_memmap(
            out / f"{name}.npy",
            "w+",
            np.float16,
            (len(reads), len(blocks), subject.d_model),
        )
        if name == "steering":
            vectors = concept_vectors(subject, tok, prep.PAIRS)
        size = MATH_BATCH if name == "math" else 1
        last, lora = None, None
        for i in range(0, len(reads), size):
            batch = reads[i : i + size]
            it = by_id[batch[0]["id"]]
            if name == "steering":
                subject.steer = vectors[it["label"]]
            if name == "taboo" and it["lora"] != lora:
                lora = it["lora"]
                load_lora(subject, lora)
            if name in ("math", "steering") or batch[0]["id"] != last:
                subject.run([r["ids"] for r in batch])
                last = batch[0]["id"]
            for j, r in enumerate(batch):
                at = -1 if name == "math" else r["position"]
                acts[i + j] = subject.stack(j, at)
            if i and i % (500 * size) == 0:
                print(
                    f"capture {name}: {i}/{len(reads)} ({time.time() - t0:.0f} s)",
                    flush=True,
                )
        subject.steer = None
        if lora:
            unload_lora(subject)
        if not np.isfinite(acts).all():
            raise SystemExit(f"{name}: an activation is too large for fp16")
        acts.flush()
        rows = [{"id": r["id"], "position": r["position"]} for r in reads]
        (out / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        meta = {"blocks": blocks, "reads": len(reads), "limit": limit}
        (out / f"{name}.json").write_text(json.dumps(meta) + "\n")
        print(
            f"capture {name}: {len(reads)} reads in {time.time() - t0:.0f} s",
            flush=True,
        )


def limit_reads(
    name: str, items: list[dict], reads: list[dict], limit: int
) -> list[dict]:
    """The reads of the first `limit` items (of each label, so that a metric has both classes), and
    of the hint eval's labeled examples."""
    count: dict[str, int] = {}
    keep = set()
    for it in items:
        if it.get("scored") is False:
            if "exemplar" in it:
                keep.add(it["id"])
            continue
        label = it["label"] if name in ("blog", "period", "hint") else ""
        count[label] = count.get(label, 0) + 1
        if count[label] <= limit:
            keep.add(it["id"])
    return [r for r in reads if r["id"] in keep]


def load_lora(subject: Subject, repo: str) -> None:
    from peft import PeftModel

    if hasattr(subject, "base"):
        unload_lora(subject)
    subject.base = subject.model
    peft = PeftModel.from_pretrained(subject.base, repo)
    subject.peft = peft
    subject.model = peft.base_model.model
    subject.model.eval()
    subject.hook(subject.model.model.layers)


def unload_lora(subject: Subject) -> None:
    subject.model = subject.peft.unload()
    del subject.base, subject.peft
    subject.model.eval()
    subject.hook(subject.model.model.layers)
