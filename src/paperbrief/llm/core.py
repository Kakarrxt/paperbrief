"""One `ask` for every engine: JSON in, JSON out, with fallback, budget, usage counts and a trace."""

from __future__ import annotations

import copy
import itertools
import json
import logging
import re
import threading
import time
from pathlib import Path

from paperbrief.config.schema import Budget, Stage
from paperbrief.secrets import scrub

log = logging.getLogger(__name__)


class AuthError(RuntimeError):
    """The engine is not logged in or the key is missing; retrying will not help."""


class ModelNotFound(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


SUBSCRIPTION = ("claude-cli", "codex-cli")
AUTH_WORDS = ("log in", "login", "authenticat", "oauth", "not signed in", "unauthorized", "api key", "api_key", "401")


class Ledger:
    """Counts calls, tokens and cost per engine; enforces the budget; writes the per-call trace."""

    def __init__(self, budget: Budget | None = None, trace_dir: Path | None = None, content: bool = False):
        self.budget = budget or Budget()
        self.trace_dir = trace_dir
        self.content = content
        self.usage: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._n = itertools.count(1)
        self._flight = 0

    def _over(self, flight: int) -> None:
        # Calls in flight count at the average cost so far, so parallel calls cannot all pass a nearly spent cap.
        b = self.budget
        done = sum(u["calls"] for u in self.usage.values())
        tokens = sum(u["tokens"] for u in self.usage.values())
        cost = sum(u["cost"] for u in self.usage.values())
        avg_tokens, avg_cost = (tokens / done, cost / done) if done else (0.0, 0.0)
        if (
            (b.max_calls and done + flight >= b.max_calls)
            or (b.max_tokens and tokens + flight * avg_tokens >= b.max_tokens)
            or (b.max_usd and cost + flight * avg_cost >= b.max_usd)
        ):
            raise BudgetExceeded(f"budget reached (calls {done}, tokens {tokens:,}, ${cost:.2f})")

    def check(self) -> None:
        with self._lock:
            self._over(self._flight)

    def reserve(self) -> None:
        """Claim one call against the budget before it starts; release() after it ends."""
        with self._lock:
            self._over(self._flight)
            self._flight += 1

    def release(self) -> None:
        with self._lock:
            self._flight = max(0, self._flight - 1)

    def record(self, engine: str, tokens: int, cost: float) -> None:
        with self._lock:
            u = self.usage.setdefault(engine, {"calls": 0, "tokens": 0, "cost": 0.0})
            u["calls"] += 1
            u["tokens"] += tokens
            u["cost"] += cost

    def line(self) -> str:
        parts = []
        for engine, u in sorted(self.usage.items()):
            s = f"{engine}: {u['calls']} calls, {u['tokens']:,} tokens"
            if u["cost"]:
                # The CLIs report what the calls would cost on the API; a subscription does not bill per call.
                s += f", ~${u['cost']:.2f}" + (" API-equivalent" if engine in SUBSCRIPTION else "")
            parts.append(s)
        return " · ".join(parts)

    def trace(
        self, label: str, stage: Stage, system: str, prompt: str, answer, error: str, seconds: float, tokens: int
    ) -> None:
        if not self.trace_dir:
            return
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        name = f"{next(self._n):03d}-{re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')[:60]}.json"
        record: dict = {
            "label": label,
            "provider": stage.provider,
            "model": stage.model,
            "effort": stage.effort,
            "seconds": round(seconds, 1),
            "tokens": tokens,
            "error": scrub(error) if error else None,
        }
        if self.content:
            # Prompts hold the profile and paper text; written only when storage.trace_content is true.
            record.update({"answer": answer, "system_prompt": system, "user_prompt": prompt})
        (self.trace_dir / name).write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")


def extract_json(text: str) -> dict:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("no JSON object in the answer")
    return json.loads(text[start : end + 1])


def strict_schema(schema: dict) -> dict:
    # OpenAI-style structured output rejects schemas unless every object is closed and lists all keys as required.
    schema = copy.deepcopy(schema)

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return schema


def _engine(provider: str):
    from paperbrief.llm import engines

    return {
        "claude-cli": engines.claude_cli,
        "codex-cli": engines.codex_cli,
        "litellm": engines.litellm_call,
        "mock": engines.mock,
    }[provider]


def ask(stage: Stage, ledger: Ledger, system: str, prompt: str, schema: dict, label: str = "call") -> dict:
    """Try the stage model, then each fallback model. Auth and budget errors stop at once."""
    models = [stage.model, *stage.fallback]
    last: Exception | None = None
    for i, model in enumerate(models):
        ledger.reserve()
        st = stage.model_copy(update={"model": model})
        start = time.monotonic()
        try:
            answer, tokens, cost = _engine(st.provider)(st, system, prompt, schema)
        except (AuthError, BudgetExceeded):
            raise
        except Exception as exc:
            ledger.record(st.provider, 0, 0.0)
            ledger.trace(label, st, system, prompt, None, f"{type(exc).__name__}: {exc}", time.monotonic() - start, 0)
            last = exc
            if i + 1 < len(models):
                log.warning("%s: %s failed (%s); trying %s", label, model, exc, models[i + 1])
            continue
        else:
            ledger.record(st.provider, tokens, cost)
        finally:
            ledger.release()
        ledger.trace(label, st, system, prompt, answer, "", time.monotonic() - start, tokens)
        return answer
    assert last is not None
    raise last
