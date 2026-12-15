"""Made steering/pairs.jsonl: 64 contrast pairs for each of the 58 concepts, with the prompt and the
model of nla-release (eval/steering/gen_pairs.py). The paper did not publish its pairs. All runs of
NLABench use this one file, so do not make it again for a submission.

  python steering/gen_pairs.py        # needs ANTHROPIC_API_KEY; about 3,700 calls
"""

import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import llm
import upstream

PAIRS_PER_CONCEPT = 64


async def main() -> None:
    src = upstream.constants("eval/steering/gen_pairs.py")
    parse = upstream.module("eval/steering/gen_pairs.py").parse
    concepts = upstream.module("eval/steering/concepts.py").CONCEPTS
    cache = HERE.parent / ".data" / "gen_pairs.jsonl"
    judge = llm.Judge({"model": src["MODEL"]}, cache, concurrency=32)

    async def one(concept: str, k: int) -> dict:
        prompt = src["PROMPT"].format(concept=concept)
        pair = await judge.ask(prompt, max_tokens=300, rep=k, parse=parse)
        if pair is None:
            raise SystemExit(f"no pair for {concept} {k}")
        return {"concept": concept, "k": k, "p1": pair[0], "p2": pair[1]}

    rows = await asyncio.gather(
        *[one(c, k) for c in concepts for k in range(PAIRS_PER_CONCEPT)]
    )
    (HERE / "pairs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"{len(rows)} pairs, ${judge.spend:.2f}")


if __name__ == "__main__":
    asyncio.run(main())
