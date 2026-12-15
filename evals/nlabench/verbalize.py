"""Reads the activations with the NLA: Neuronpedia's NLA verbalizer (apps/nla, vLLM), with a patch
for NLAs that read more than one vector. It writes verbs/<set>.jsonl: one row for each read and
sample. A run that stops can start again.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
NP_DIR = Path(os.environ.get("NEURONPEDIA_DIR") or HERE / ".neuronpedia")

# The samples of each read and the token limit, from nla-release.
SAMPLING = {
    "blog": (1, 256),
    "period": (1, 256),
    "claims": (1, 256),
    "hint": (1, 256),
    "steering": (3, 250),
    "math": (5, 250),
    "taboo": (1, 256),
}
MEMORY = float(os.environ.get("NLA_MEMORY_FRACTION", "0.85"))
CONCURRENCY = int(os.environ.get("NLA_CONCURRENCY", "192"))


def rows_of(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().split("\n") if x]


class Reader:
    def __init__(self, nla: str, slots: int) -> None:
        sys.path.insert(0, str(NP_DIR / "apps" / "nla"))
        from verbalizer import Verbalizer

        self.v = Verbalizer(
            nla,
            num_slots=slots,
            backend="vllm",
            mem_fraction_static=MEMORY,
            max_model_len=2048,
        )
        # The paper's sampling. Without it, the verbalizer uses the checkpoint's own settings.
        self.sampling = self.v.sampling_settings(
            temperature=1.0, top_k=-1, top_p=1.0, presence_penalty=0.0
        )

    async def read(
        self, acts: Path, verbs: Path, names: list[str], samples: dict
    ) -> None:
        await self.v.aload()
        for name in names:
            await self.read_set(name, acts, verbs, samples.get(name))

    async def read_set(
        self, name: str, acts: Path, verbs: Path, samples: int | None
    ) -> None:
        stack = np.load(acts / f"{name}.npy", mmap_mode="r")
        reads = rows_of(acts / f"{name}.jsonl")
        n, max_tokens = SAMPLING[name]
        path = verbs / f"{name}.jsonl"
        have = {(r["id"], r["position"], r["sample"]) for r in rows_of(path)}
        todo = [
            (i, r, s)
            for s in range(samples or n)
            for i, r in enumerate(reads)
            if (r["id"], r["position"], s) not in have
        ]
        if not todo:
            return
        t0 = time.time()
        queue = iter(todo)
        count = 0
        with open(path, "a") as f:  # noqa: ASYNC230

            async def work() -> None:
                nonlocal count
                for i, r, s in queue:
                    text = await self.v.async_generate(
                        np.asarray(stack[i], np.float32).reshape(-1),
                        sampling=self.sampling,
                        max_new_tokens=max_tokens,
                    )
                    row = {
                        "id": r["id"],
                        "position": r["position"],
                        "sample": s,
                        "text": text,
                    }
                    f.write(json.dumps(row) + "\n")
                    count += 1
                    if count % 2000 == 0:
                        f.flush()
                        rate = count / (time.time() - t0)
                        print(
                            f"read {name}: {count}/{len(todo)} ({rate:.1f}/s)",
                            flush=True,
                        )

            await asyncio.gather(*[work() for _ in range(CONCURRENCY)])
        print(f"read {name}: {count} texts in {time.time() - t0:.0f} s", flush=True)


def verbalize(
    nla: str, slots: int, acts: Path, verbs: Path, names: list[str], samples: dict
) -> None:
    verbs.mkdir(parents=True, exist_ok=True)
    reader = Reader(nla, slots)
    try:
        asyncio.run(reader.read(acts, verbs, names, samples))
    finally:
        reader.v.shutdown()
