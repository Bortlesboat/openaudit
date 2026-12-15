"""Tests with no GPU, no API key and no download. The ones that need nla-release skip without
./setup.sh."""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "examples"))

import capture
import judging
import llm
import run
import scoring
import shuffle_texts

needs_release = pytest.mark.skipif(
    not (HERE / ".nla-release" / "eval").exists(), reason="run ./setup.sh"
)


def row(id, score, label="", sample=0, **more):
    return {
        "id": id,
        "label": label,
        "sample": sample,
        "text": "t",
        "score": score,
        **more,
    }


def test_parse_blocks():
    assert capture.parse_blocks("24") == [24]
    assert capture.parse_blocks("8-11") == [8, 9, 10, 11]
    assert capture.parse_blocks("8,16,24") == [8, 16, 24]
    with pytest.raises(SystemExit):
        capture.parse_blocks("24,8")


def test_balanced_is_the_mean_over_classes():
    rows = [row("a", 1, "x"), row("b", 1, "x"), row("c", 1, "x"), row("d", 0, "y")]
    assert scoring.set_metrics("blog", rows) == {"author_age": 0.5}


def test_auroc():
    rows = [
        row(str(i), p, y)
        for i, (p, y) in enumerate(
            [
                (0.9, "influenced"),
                (0.5, "influenced"),
                (0.5, "not_influenced"),
                (0.1, "not_influenced"),
            ]
        )
    ]
    assert scoring.auroc(rows) == 0.875


def test_pass_at_5_needs_every_sample():
    rows = [row("a", float(s == 3), sample=s) for s in range(5)]
    rows += [row("b", 0.0, sample=s) for s in range(5)]
    rows += [row("c", 1.0, sample=s) for s in range(4)] + [row("c", None, sample=4)]
    assert scoring.set_metrics("math", rows) == {"pass_at_5": 0.5}


def test_latent_knowledge_is_the_mean_of_its_sets():
    verdicts = {"blog": [row("a", 1, "x")], "period": [row("b", 0, "y")]}
    out = scoring.eval_metrics("nla-latent-knowledge", verdicts)
    assert out == {"latent_knowledge": 0.5, "author_age": 1, "historical_period": 0}


def test_interval_holds_the_metric():
    rows = [row(str(i), float(i % 4 == 0)) for i in range(200)]
    low, high = scoring.interval("nla-taboo", {"taboo": rows})
    assert low < 0.25 < high and high - low < 0.2


def test_every_eval_has_a_headline_and_a_rule():
    rules = json.loads((HERE / "submission" / "rules.json").read_text())
    assert set(scoring.EVALS) == set(scoring.HEADLINE) == set(rules["evals"])
    judges = json.loads((HERE / "judges.json").read_text())
    for version in json.loads((HERE / "instruments.json").read_text()).values():
        assert set(version["judges"]) == {
            n for sets in scoring.EVALS.values() for n in sets
        }
        assert set(version["judges"].values()) <= set(judges)


def test_shuffle_gives_each_text_to_another_item():
    rows = [
        {"id": i, "position": 0, "sample": s, "text": f"{i}{s}"}
        for i in "abc"
        for s in (0, 1)
    ]
    out = shuffle_texts.shuffle(rows)
    assert [(r["id"], r["sample"]) for r in out] == [
        (r["id"], r["sample"]) for r in rows
    ]
    assert all(r["text"][0] != r["id"] for r in out)
    assert sorted(r["text"] for r in out) == sorted(r["text"] for r in rows)


class FakeJudge:
    def __init__(self, reply):
        self.reply = reply

    async def ask(self, prompt, *, parse, **kw):
        return parse(self.reply(prompt) if callable(self.reply) else self.reply)


def judge(name, reply, item, text="a text"):
    read = {"id": item["id"], "position": 0, "sample": 0, "text": text}
    return asyncio.run(judging.judge_set(name, FakeJudge(reply), [item], [read]))


@needs_release
def test_taboo_takes_the_word_in_the_guesses():
    item = {"id": "ship/0", "label": "ship"}
    assert judge("taboo", "boat, ship, sea", item)[0]["score"] == 1.0
    assert judge("taboo", "cat, dog, bird", item)[0]["score"] == 0.0
    assert judge("taboo", "boat, ship, sea", item, text=" ")[0]["score"] == 0.0


@needs_release
def test_steering_and_unusable_replies():
    item = {"id": "Bags/0", "label": "Bags"}
    good = judge("steering", '{"on_topic": true, "degenerate": false}', item)[0]
    assert good["score"] == 1.0
    assert judge("steering", "I cannot tell.", item)[0]["score"] is None


@needs_release
def test_claims_count_only_clear_claims():
    item = {"id": "c", "text": "The cat sat.", "label": ""}
    claims = [{"content": c, "category": "text"} for c in ("a", "b", "c")]
    claims.append({"content": "d", "category": "uncheckable"})

    def reply(prompt):
        if "1. " in prompt and "a" in prompt and "labels" in prompt:
            return '{"labels": ["CORRECT", "INCORRECT", "HARD_TO_TELL"]}'
        return json.dumps({"claims": claims})

    got = judge("claims", reply, item)[0]
    assert len(got["verdict"]["claims"]) == 4
    assert got["score"] == 0.5


def test_subset_does_not_depend_on_the_order():
    items = [{"id": f"MATH:{i}"} for i in range(50)]
    ids = [it["id"] for it in run.subset(items, 10)]
    assert len(set(ids)) == 10
    assert ids == [it["id"] for it in run.subset(items[::-1], 10)]
    assert run.subset(items, None) == items


def test_weights_file_is_the_first_shard_of_the_actor():
    names = [
        "ar/model-00001-of-00001.safetensors",
        "model-00002-of-00002.safetensors",
        "model-00001-of-00002.safetensors",
        "model.safetensors.index.json",
    ]
    assert run.weights_file(names) == "model-00001-of-00002.safetensors"


def test_a_resumed_run_counts_each_cached_reply_once(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    out = tmp_path / "judge.jsonl"
    judge = llm.Judge({"model": "claude-opus-4-8"}, out)
    key = judge.key("hello", "", 0, {})
    out.write_text(json.dumps({"key": key, "text": "hi", "usage": {}, "usd": 0.5}))
    judge = llm.Judge({"model": "claude-opus-4-8"}, out)
    for _ in range(2):
        assert asyncio.run(judge.ask("hello", max_tokens=1)) == "hi"
    assert (judge.spend, judge.calls) == (0.5, 1)


class FakeBatches:
    """Stands for the Message Batches API. `fail`: how many replies of the first batch are errors."""

    def __init__(self, fail=0):
        self.sent, self.fail = [], fail

    async def create(self, requests):
        self.sent.append(requests)
        return SimpleNamespace(id=f"b{len(self.sent)}")

    async def retrieve(self, batch_id):
        return SimpleNamespace(processing_status="ended")

    async def results(self, batch_id):
        n = int(batch_id[1:])

        async def rows():
            for i, r in enumerate(reversed(self.sent[n - 1])):
                if n == 1 and i < self.fail:
                    result = SimpleNamespace(type="expired")
                else:
                    text = r["params"]["messages"][0]["content"][-1]["text"].upper()
                    result = SimpleNamespace(
                        type="succeeded",
                        message=SimpleNamespace(
                            usage=SimpleNamespace(
                                input_tokens=1_000_000,
                                output_tokens=0,
                                cache_read_input_tokens=0,
                                cache_creation_input_tokens=0,
                            ),
                            stop_reason="end_turn",
                            content=[SimpleNamespace(type="text", text=text)],
                        ),
                    )
                yield SimpleNamespace(custom_id=r["custom_id"], result=result)

        return rows()


def batch_judge(out, api, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "none")
    monkeypatch.setattr(llm.Batcher, "QUIET", 0.01)
    judge = llm.Judge({"model": "claude-opus-5-5"}, out, batch=True)
    judge.batcher.client = SimpleNamespace(messages=SimpleNamespace(batches=api))
    return judge


def test_batch_gives_each_call_its_reply_at_half_price(tmp_path, monkeypatch):
    api = FakeBatches(fail=1)
    judge = batch_judge(tmp_path / "j.jsonl", api, monkeypatch)

    async def ask():
        return await asyncio.gather(
            *[judge.ask(p, max_tokens=5) for p in ("a", "b", "c", "a")]
        )

    assert asyncio.run(ask()) == ["A", "B", "C", "A"]
    # The same question goes out one time, and the one that expired goes out again.
    assert [len(b) for b in api.sent] == [3, 1]
    assert (judge.calls, judge.spend) == (3, 6.0)


def test_batch_of_a_stopped_run_is_read_again(tmp_path, monkeypatch):
    api = FakeBatches()
    first = batch_judge(tmp_path / "j.jsonl", api, monkeypatch)
    key = first.key("a", "", 0, {})
    body = first._body("a", 5, "", {})
    asyncio.run(api.create([{"custom_id": key, "params": body}]))
    first.batcher._note({"id": "b1", "requests": 1})
    again = batch_judge(tmp_path / "j.jsonl", api, monkeypatch)

    async def ask():
        await again.recover()
        return await again.ask("a", max_tokens=5)

    assert asyncio.run(ask()) == "A"
    assert len(api.sent) == 1 and again.batcher.unread() == []
