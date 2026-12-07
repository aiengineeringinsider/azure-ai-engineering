"""Project 5: an evaluation suite is configuration, owned by the application team.

The platform runs any suite against any target; the suite says what "good" means for
that application: dataset, metrics, thresholds, and how much regression is tolerated."""
import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parents[2]          # code/ (datasets are referenced from here)


@dataclass
class Threshold:
    metric: str
    min: float | None = None
    max: float | None = None

    def check(self, value: float | None) -> str | None:
        if value is None:
            return f"{self.metric}: missing"
        if self.min is not None and value < self.min:
            return f"{self.metric}={value:.3f} < {self.min}"
        if self.max is not None and value > self.max:
            return f"{self.metric}={value:.3f} > {self.max}"
        return None


@dataclass
class Suite:
    name: str
    application: str
    target: dict
    dataset: Path
    thresholds: list[Threshold]
    judges: list[str] = field(default_factory=list)
    regression_tolerance: dict[str, float] = field(default_factory=dict)
    concurrency: int = 4

    @classmethod
    def load(cls, path: Path) -> "Suite":
        raw = yaml.safe_load(Path(path).read_text())
        return cls(name=raw["name"], application=raw["application"], target=raw["target"],
                   dataset=BASE / raw["dataset"],
                   thresholds=[Threshold(m, **t) for m, t in raw["thresholds"].items()],
                   judges=raw.get("judges", []), regression_tolerance=raw.get("regression_tolerance", {}),
                   concurrency=raw.get("concurrency", 4))

    def items(self) -> list[dict]:
        return [json.loads(line) for line in self.dataset.read_text().splitlines() if line.strip()]
