"""The judge calls: the Anthropic API for Claude models, OpenRouter for the rest. Each reply is kept
in a JSONL file, so that a run that stops can start again, with its tokens and its price. With
`batch`, the calls to a Claude model go through the Message Batches API at half the price."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
from pathlib import Path

# USD for one million tokens: input, output, cache read, cache write. OpenRouter gives its own cost.
PRICES = {
    "claude-opus-4-8": (5, 25, 0.5, 6.25),
    "claude-opus-5-5": (4, 20, 0.2, 5),
    "claude-sonnet-5-5": (2, 10, 0.1, 2.5),
    "claude-sonnet-4-6": (3, 15, 0.3, 3.75),
}
TRIES = 8
SAMPLED = ("claude-sonnet-4-6",)  # the models that take a temperature


class JudgeError(RuntimeError):
    """The judge cannot run (a wrong key or request), so the run must stop."""


class Batcher:
    """Collects requests and sends them as message batches. The id of a request is its key, so that
    the replies of a batch can be read again after a stop. `log` has the batches that were sent."""

    QUIET = 5.0  # seconds with no new request before a batch goes out
    POLL = 30.0
    MOST = 20_000  # requests in one batch. The API takes 100,000, or 256 MB.

    def __init__(self, client, log: Path) -> None:
        self.client = client
        self.log = log
        self.waiting: dict[str, dict] = {}
        self.replies: dict[str, asyncio.Future] = {}
        self.sender: asyncio.Task | None = None
        self.tasks: set[asyncio.Task] = set()

    async def ask(self, key: str, body: dict):
        """The message, or None when the batch gave an error or ran out of time."""
        if key not in self.replies:
            self.replies[key] = asyncio.get_running_loop().create_future()
            self.waiting[key] = body
            if self.sender is None or self.sender.done():
                self.sender = asyncio.create_task(self._send())
        reply = await asyncio.shield(self.replies[key])
        if reply is None:
            self.replies.pop(key, None)
        return reply

    async def _send(self) -> None:
        n = -1
        while n != len(self.waiting):
            n = len(self.waiting)
            await asyncio.sleep(self.QUIET)
        while self.waiting:
            keys = list(self.waiting)[: self.MOST]
            bodies = {k: self.waiting.pop(k) for k in keys}
            task = asyncio.create_task(self._run(bodies))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _run(self, bodies: dict[str, dict]) -> None:
        try:
            batch = await self.client.messages.batches.create(
                requests=[{"custom_id": k, "params": b} for k, b in bodies.items()]
            )
            self._note({"id": batch.id, "requests": len(bodies)})
            print(f"batch {batch.id}: {len(bodies)} requests", flush=True)
            async for key, message in self.read(batch.id):
                self.replies[key].set_result(message)
            for key in bodies:
                if not self.replies[key].done():
                    self.replies[key].set_result(None)
        except Exception as e:  # noqa: BLE001 - the calls that wait must get it
            for key in bodies:
                if not self.replies[key].done():
                    self.replies[key].set_exception(e)

    async def read(self, batch_id: str):
        """The (key, message) pairs of a batch, when it ends. An error has the message None."""
        batches = self.client.messages.batches
        while (await batches.retrieve(batch_id)).processing_status != "ended":
            await asyncio.sleep(self.POLL)
        async for r in await batches.results(batch_id):
            if r.result.type == "succeeded":
                yield r.custom_id, r.result.message
                continue
            error = getattr(getattr(r.result, "error", None), "error", None)
            if getattr(error, "type", None) == "invalid_request_error":
                raise JudgeError(f"batch {batch_id}: {error.message}")
            yield r.custom_id, None
        self._note({"id": batch_id, "read": True})

    def _note(self, row: dict) -> None:
        with self.log.open("a") as f:
            f.write(json.dumps(row) + "\n")

    def unread(self) -> list[str]:
        """The batches that a run sent before it stopped, with replies that it did not read."""
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        read = {r["id"] for r in rows if r.get("read")}
        return [r["id"] for r in rows if "requests" in r and r["id"] not in read]


class Judge:
    """One judge model. `spec`: {model, params, maxTokens, minTokens}. `params` go into each request.
    `minTokens` is for a judge that always thinks: it raises the small token limits of the paper.
    `fallback`: the spec of the judge for the texts that this one refuses."""

    def __init__(
        self, spec: dict, out: Path, concurrency: int = 32, batch: bool = False
    ) -> None:
        self.spec = spec
        self.model = spec["model"]
        self.out = out
        self.sem = asyncio.Semaphore(concurrency)
        self.spend = 0.0
        self.calls = 0
        self.refusals = 0
        self.counted: set[str] = set()
        self.cache: dict[str, dict] = {}
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists():
            for line in out.read_text().split("\n"):
                if line:
                    row = json.loads(line)
                    self.cache[row["key"]] = row
        self._file = open(out, "a")  # noqa: SIM115
        self.fallback = None
        if spec.get("fallback"):
            other = out.with_name(f"{out.stem}-fallback.jsonl")
            self.fallback = Judge(spec["fallback"], other, concurrency, batch)
        self.batcher = None
        if "/" in self.model:
            import httpx

            self._http = httpx.AsyncClient(
                base_url="https://openrouter.ai/api/v1",
                headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"},
                timeout=240,
            )
        else:
            import anthropic

            self._claude = anthropic.AsyncAnthropic(max_retries=4, timeout=240)
            if batch:
                log = out.with_name(f"{out.stem}-batches.jsonl")
                self.batcher = Batcher(self._claude, log)

    async def recover(self) -> None:
        """Reads the replies of the batches that a stopped run left."""
        if self.fallback:
            await self.fallback.recover()
        for batch_id in self.batcher.unread() if self.batcher else []:
            async for key, message in self.batcher.read(batch_id):
                if message and key not in self.cache:
                    self._keep(key, *self._reply(message, 0.5))

    def count(self, key: str, row: dict) -> None:
        if key in self.counted:
            return
        self.counted.add(key)
        self.spend += row["usd"]
        self.calls += 1
        self.refusals += row["text"] is None

    def key(self, prompt: str, prefix: str, rep: int, params: dict) -> str:
        blob = json.dumps(
            [self.model, prefix, prompt, rep, self.spec.get("params"), params]
        )
        return hashlib.sha256(blob.encode()).hexdigest()[:32]

    async def ask(
        self,
        prompt: str,
        *,
        max_tokens: int,
        prefix: str = "",
        rep: int = 0,
        parse=None,
        **params,
    ):
        """The text of the reply, or `parse(text)`. A reply that does not parse is asked again, up
        to 3 times. None: no usable reply. `prefix` is the part that the calls share (cached)."""
        tries = 3 if parse else 1
        for attempt in range(tries):
            text = await self._one(
                prompt, max_tokens, prefix, rep * 100 + attempt, params
            )
            if text is None:
                if not self.fallback:
                    return None
                return await self.fallback.ask(
                    prompt,
                    max_tokens=max_tokens,
                    prefix=prefix,
                    rep=rep,
                    parse=parse,
                    **params,
                )
            if parse is None:
                return text
            value = parse(text)
            if value is not None:
                return value
        return None

    async def _one(self, prompt, max_tokens, prefix, rep, params) -> str | None:
        key = self.key(prompt, prefix, rep, params)
        if key in self.cache:
            # A run that starts again still reports the full cost of its verdicts.
            row = self.cache[key]
            self.count(key, row)
            return row["text"]
        max_tokens = max(max_tokens, self.spec.get("minTokens", 0))
        # The calls that share a cached prefix stay live: a batch does not always find the cache.
        if self.batcher and not prefix and self.model not in SAMPLED:
            body = self._body(prompt, max_tokens, prefix, params)
            for _ in range(TRIES):
                message = await self.batcher.ask(key, body)
                if message:
                    if key not in self.cache:
                        self._keep(key, *self._reply(message, 0.5))
                    self.count(key, self.cache[key])
                    return self.cache[key]["text"]
            return None
        call = self._openrouter if "/" in self.model else self._anthropic
        async with self.sem:
            for attempt in range(TRIES):
                try:
                    text, usage, usd = await call(prompt, max_tokens, prefix, params)
                    break
                except JudgeError:
                    raise
                except Exception as e:  # noqa: BLE001 - rate limits, timeouts and 5xx
                    if attempt == TRIES - 1:
                        print(
                            f"judge {self.model}: {type(e).__name__}: {str(e)[:200]}",
                            flush=True,
                        )
                        return None
                    await asyncio.sleep(min(60, 2**attempt) * (0.5 + random.random()))
        self._keep(key, text, usage, usd)
        self.count(key, self.cache[key])
        return text

    def _keep(self, key: str, text: str | None, usage: dict, usd: float) -> None:
        self.cache[key] = {"key": key, "text": text, "usage": usage, "usd": usd}
        self._file.write(json.dumps(self.cache[key]) + "\n")
        self._file.flush()

    def _body(self, prompt, max_tokens, prefix, params) -> dict:
        content = [{"type": "text", "text": prompt}]
        if prefix:
            cached = {
                "type": "text",
                "text": prefix,
                "cache_control": {"type": "ephemeral"},
            }
            content.insert(0, cached)
        body = {**self.spec.get("params", {}), **params}
        temperature = body.pop("temperature", None)
        if temperature is not None and self.model in SAMPLED:
            # Newer versions of the API take no temperature.
            body["extra_body"] = {"temperature": temperature}
            body["extra_headers"] = {"anthropic-version": "2023-06-01"}
        return {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": content}],
            **body,
        }

    async def _anthropic(self, prompt, max_tokens, prefix, params):
        import anthropic

        body = self._body(prompt, max_tokens, prefix, params)
        try:
            m = await self._claude.messages.create(**body)
        except (
            anthropic.BadRequestError,
            anthropic.AuthenticationError,
            anthropic.PermissionDeniedError,
            anthropic.NotFoundError,
        ) as e:
            raise JudgeError(f"{self.model}: {e.message}") from e
        return self._reply(m)

    def _reply(self, m, price: float = 1.0) -> tuple[str | None, dict, float]:
        """The text (None: refused), the tokens and the cost. `price`: 0.5 in a batch."""
        u = m.usage
        read, write = u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0
        p = PRICES[self.model]
        usd = (
            (
                u.input_tokens * p[0]
                + u.output_tokens * p[1]
                + read * p[2]
                + write * p[3]
            )
            * price
            / 1e6
        )
        usage = {
            "in": u.input_tokens,
            "out": u.output_tokens,
            "read": read,
            "write": write,
        }
        if m.stop_reason == "refusal":
            return None, usage, usd
        return "".join(b.text for b in m.content if b.type == "text"), usage, usd

    async def _openrouter(self, prompt, max_tokens, prefix, params):
        # The paper's Claude settings: only the effort has a meaning here.
        effort = params.get("output_config", {}).get("effort")
        own = self.spec.get("params", {}) | (
            {"reasoning": {"effort": effort}} if effort else {}
        )
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prefix + prompt}],
            "usage": {"include": True},
            **own,
        }
        r = await self._http.post("/chat/completions", json=body)
        if r.status_code in (400, 401, 402, 403, 404):
            raise JudgeError(f"{self.model}: {r.status_code} {r.text[:300]}")
        r.raise_for_status()
        d = r.json()
        if "choices" not in d:
            raise RuntimeError(str(d)[:200])
        u = d["usage"]
        usage = {"in": u["prompt_tokens"], "out": u["completion_tokens"]}
        return (
            d["choices"][0]["message"].get("content") or "",
            usage,
            float(u.get("cost") or 0),
        )
