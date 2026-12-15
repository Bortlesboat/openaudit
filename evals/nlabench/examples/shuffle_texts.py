"""A control for the judges: gives each text of a run to another item of the same set. The texts look
the same, but tell nothing about their item, so the scores show what an eval gives for no
information.

  python3 examples/shuffle_texts.py out/my-nla out/my-nla-shuffled
  ./run.sh --nla <the same NLA> --stages judge --out out/my-nla-shuffled
"""

import json
import random
import shutil
import sys
from pathlib import Path


def shuffle(rows: list[dict]) -> list[dict]:
    """The same items, positions and samples. All texts of one item go to one other item."""
    ids = list(dict.fromkeys(r["id"] for r in rows))
    order = ids[:]
    random.Random(0).shuffle(order)
    after = dict(zip(order, order[1:] + order[:1], strict=True))
    texts: dict[str, list[str]] = {}
    for r in rows:
        texts.setdefault(r["id"], []).append(r["text"])
    seen: dict[str, int] = {}
    out = []
    for r in rows:
        k = seen[r["id"]] = seen.get(r["id"], -1) + 1
        given = texts[after[r["id"]]]
        out.append(r | {"text": given[k % len(given)]})
    return out


def main(src: Path, dst: Path) -> None:
    (dst / "verbs").mkdir(parents=True)
    shutil.copy(src / "run.json", dst / "run.json")
    for path in sorted((src / "verbs").glob("*.jsonl")):
        rows = [json.loads(x) for x in path.read_text().split("\n") if x]
        out = "".join(json.dumps(r) + "\n" for r in shuffle(rows))
        (dst / "verbs" / path.name).write_text(out)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
