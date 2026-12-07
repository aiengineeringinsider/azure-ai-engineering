"""Section 12.5: cost per request from token usage.

Prices live in a versioned file, not in code, because they change and differ by
region, deployment type (Global, Data Zone, Regional), and agreement. The values
in prices.json are placeholders: replace them with the prices on your Azure price
sheet before you trust any cost figure."""
import json
from dataclasses import dataclass
from pathlib import Path

PRICES_FILE = Path(__file__).with_name("prices.json")


@dataclass(frozen=True)
class Price:
    input_per_1m: float
    output_per_1m: float
    cached_input_per_1m: float | None = None


class PriceTable:
    def __init__(self, prices: dict[str, Price], version: str):
        self.prices, self.version = prices, version

    @classmethod
    def load(cls, path: Path = PRICES_FILE) -> "PriceTable":
        raw = json.loads(path.read_text())
        return cls({name: Price(**p) for name, p in raw["deployments"].items()}, raw["version"])

    def cost(self, model: str, input_tokens: int, output_tokens: int, cached_input_tokens: int = 0) -> float | None:
        """USD for one call, or None for an unknown model: an unpriced model must show
        up as a gap on the dashboard, never as zero cost."""
        p = self.prices.get(model)
        if p is None:
            return None
        cached = min(cached_input_tokens, input_tokens) if p.cached_input_per_1m is not None else 0
        return ((input_tokens - cached) * p.input_per_1m
                + cached * (p.cached_input_per_1m or 0.0)
                + output_tokens * p.output_per_1m) / 1_000_000
