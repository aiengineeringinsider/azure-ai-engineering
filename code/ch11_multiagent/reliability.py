"""Reliability primitives for multi-agent systems.

Every agent call is a remote call to a non-deterministic service. Treat it like any
other dependency: bound it in time, money, and repetition; retry only what is
transient; make every side effect idempotent; and park what cannot be finished.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

T = TypeVar("T")


class BudgetExceeded(Exception):
    """Raised when a run would exceed its token, cost, step, or time budget."""


@dataclass
class Budget:
    """Shared by every agent in one run. Check before a call, charge after it."""
    max_tokens: int = 200_000
    max_usd: float = 2.00
    max_steps: int = 40
    deadline_s: float = 600.0
    usd_per_1k_in: float = 0.00025          # set from your deployment's price sheet
    usd_per_1k_out: float = 0.002
    tokens: int = 0
    usd: float = 0.0
    steps: int = 0
    started: float = field(default_factory=time.monotonic)

    def check(self, what: str = "call") -> None:
        if self.tokens >= self.max_tokens:
            raise BudgetExceeded(f"token budget exhausted before {what}")
        if self.usd >= self.max_usd:
            raise BudgetExceeded(f"cost budget exhausted before {what}")
        if self.steps >= self.max_steps:
            raise BudgetExceeded(f"step budget exhausted before {what}")
        if self.remaining_s() <= 0:
            raise BudgetExceeded(f"deadline passed before {what}")

    def charge(self, usage: dict | None) -> None:
        usage = usage or {}
        tin, tout = usage.get("input_token_count", 0) or 0, usage.get("output_token_count", 0) or 0
        self.steps += 1
        self.tokens += tin + tout
        self.usd += tin / 1000 * self.usd_per_1k_in + tout / 1000 * self.usd_per_1k_out

    def remaining_s(self) -> float:
        return self.deadline_s - (time.monotonic() - self.started)


class TransientError(Exception):
    """Errors worth retrying: throttling, timeouts, 5xx."""


def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, (TransientError, asyncio.TimeoutError, ConnectionError)):
        return True
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return status in (408, 429, 500, 502, 503, 504)


async def call_with_retry(fn: Callable[[], Awaitable[T]], *, attempts: int = 4, timeout_s: float = 60.0,
                          base_delay: float = 1.0, budget: Budget | None = None,
                          sleep=asyncio.sleep) -> T:
    """Timeout per attempt, exponential backoff with full jitter, transient errors only,
    and never past the run's deadline."""
    for attempt in range(1, attempts + 1):
        try:
            limit = min(timeout_s, budget.remaining_s()) if budget else timeout_s
            return await asyncio.wait_for(fn(), timeout=max(limit, 0.001))
        except Exception as exc:
            if attempt == attempts or not is_transient(exc):
                raise
            delay = random.uniform(0, base_delay * 2 ** (attempt - 1))
            retry_after = getattr(exc, "retry_after", None)
            await sleep(max(delay, float(retry_after or 0)))
    raise AssertionError("unreachable")


class StepStore(Protocol):
    def get(self, key: str) -> dict | None: ...
    def put(self, key: str, value: dict) -> None: ...


class MemoryStepStore:
    def __init__(self) -> None:
        self.data: dict[str, dict] = {}

    def get(self, key):
        return self.data.get(key)

    def put(self, key, value):
        self.data[key] = json.loads(json.dumps(value, default=str))


def step_key(run_id: str, step: str, payload: Any = None) -> str:
    """Deterministic key: same run, same step, same input -> same key."""
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return f"{run_id}:{step}:{digest}"


async def once(store: StepStore, key: str, fn: Callable[[], Awaitable[dict]]) -> dict:
    """Run a step at most once per key and checkpoint its result. A redelivered message
    or a restarted worker resumes from the last completed step instead of repeating it."""
    if (done := store.get(key)) is not None:
        return done
    result = await fn()
    store.put(key, result)
    return result


class LoopGuard:
    """Detects an agent or agent group repeating itself: the same action with the same
    input more than `max_repeats` times, or more than `max_turns` turns in total."""

    def __init__(self, max_repeats: int = 2, max_turns: int = 12) -> None:
        self.max_repeats, self.max_turns = max_repeats, max_turns
        self.seen: dict[str, int] = {}
        self.turns = 0

    def observe(self, actor: str, action: str, payload: Any) -> None:
        self.turns += 1
        if self.turns > self.max_turns:
            raise BudgetExceeded(f"turn limit {self.max_turns} reached")
        k = f"{actor}|{action}|{json.dumps(payload, sort_keys=True, default=str)}"
        self.seen[k] = self.seen.get(k, 0) + 1
        if self.seen[k] > self.max_repeats:
            raise BudgetExceeded(f"{actor} repeated {action} with the same input {self.seen[k]} times")
