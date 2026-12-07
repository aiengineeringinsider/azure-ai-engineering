"""Lab: API-level hardening for Project 2 (OWASP LLM10, unbounded consumption).

Per-user rate limits stop one caller from draining the token budget of everyone else;
the limit sits in front of the queue, so a flood never reaches the agents. Use the API
Management llm-token-limit policy at the gateway as well: this check protects the app
even when someone calls it without the gateway."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class TokenBucket:
    rate_per_min: float
    burst: int
    clock: Callable[[], float] = time.monotonic
    _state: dict[str, tuple[float, float]] = field(default_factory=dict)

    def allow(self, key: str, cost: float = 1.0) -> bool:
        now = self.clock()
        tokens, last = self._state.get(key, (float(self.burst), now))
        tokens = min(self.burst, tokens + (now - last) * self.rate_per_min / 60)
        if tokens < cost:
            self._state[key] = (tokens, now)
            return False
        self._state[key] = (tokens - cost, now)
        return True
