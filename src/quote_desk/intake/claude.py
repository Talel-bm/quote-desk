"""Claude as the reading model (Claude Haiku 5.5 by default), behind the LLMClient port.

The model only reads: it gets the email as data, returns JSON, and has no tools (ADR 8).
Its answer still goes through the same validation and re-ask loop as any model
(`intake/extract.py`): the API's own structured-output mode is not used because the
request schema has an open `config` object per product family, which strict schemas
reject; our Pydantic check is the gate either way.

Every call records its tokens and seconds in `last_usage`, so a run can report its cost.
`GatedLLM` caps how many calls a public demo makes per day; past the cap it answers with
the rules model instead of failing.
"""

import re
import threading
import time
from datetime import UTC, datetime
from typing import Any

import anthropic

from quote_desk.intake.llm import FakeLLM, LLMClient

PRICE_PER_MTOK = {"claude-haiku-5-5": (0.10, 0.50)}  # input, output (USD), prompts < 100K
FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)


class ClaudeLLM:
    def __init__(
        self, api_key: str, model: str = "claude-haiku-5-5", timeout: float = 60.0
    ) -> None:
        self.name = model
        self.model = model
        self.client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=2)
        self.last_usage: dict[str, float] = {}
        self.total_usd = 0.0  # every call, retries included (audit 7a #6)

    def complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        started = time.perf_counter()
        response = self.client.messages.create(
            model=self.model,
            max_tokens=4000,
            system=system,
            output_config={"effort": "low"},  # extraction is a simple task
            messages=[{"role": "user", "content": user}],
        )
        usage = response.usage
        price_in, price_out = PRICE_PER_MTOK.get(self.model, (0.0, 0.0))
        self.last_usage = {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "seconds": round(time.perf_counter() - started, 3),
            "usd": (usage.input_tokens * price_in + usage.output_tokens * price_out) / 1e6,
        }
        self.total_usd += self.last_usage["usd"]
        if response.stop_reason == "refusal":
            return "{}"  # invalid on purpose: the extract loop re-asks, then gives up
        text = "".join(b.text for b in response.content if b.type == "text")
        return FENCE.sub("", text.strip())


class GatedLLM:
    """A model with a daily call budget; past it, the rules model answers (and says so)."""

    def __init__(self, inner: LLMClient, daily_limit: int) -> None:
        self.inner, self.daily_limit = inner, daily_limit
        self.name = inner.name
        self.fallback = FakeLLM()
        self.day, self.used = "", 0
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            today = datetime.now(UTC).strftime("%Y-%m-%d")
            if today != self.day:
                self.day, self.used = today, 0
            if self.used >= self.daily_limit:
                return False
            self.used += 1
            return True

    def complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        """The inner model while the budget lasts; `name` always says who answered."""
        if self.allow():
            self.name = self.inner.name
            return self.inner.complete(system, user, schema)
        self.name = "rules (daily limit reached)"  # audit 7a #1: the log names who answered
        return self.fallback.complete(system, user, schema)
