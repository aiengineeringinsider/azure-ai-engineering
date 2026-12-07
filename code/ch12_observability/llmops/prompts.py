"""Section 12.2: prompts are versioned artifacts.

A prompt lives in Git as a file with a small header. The registry gives every prompt a
semantic version chosen by its author and a content hash computed from the text, so
a silent edit without a version bump is caught in CI, and every trace and evaluation
records exactly which prompt produced it."""
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"


@dataclass(frozen=True)
class Prompt:
    id: str
    version: str
    text: str
    model_hint: str = ""

    @property
    def sha(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()[:12]

    @property
    def ref(self) -> str:
        """Value recorded on spans and eval runs, for example 'support-answer@1.3.0+3f2a9c1d0b4e'."""
        return f"{self.id}@{self.version}+{self.sha}"

    def render(self, **values: str) -> str:
        out = self.text
        for k, v in values.items():
            out = out.replace("{{" + k + "}}", v)
        if "{{" in out:
            raise ValueError(f"unfilled placeholder in {self.id}")
        return out


def parse(path: Path) -> Prompt:
    """File format: a '---' header of key: value lines, then the prompt text."""
    raw = path.read_text()
    _, header, body = raw.split("---", 2)
    meta = dict(line.split(":", 1) for line in header.strip().splitlines())
    meta = {k.strip(): v.strip() for k, v in meta.items()}
    return Prompt(id=meta["id"], version=meta["version"], text=body.strip(), model_hint=meta.get("model", ""))


class PromptRegistry:
    def __init__(self, directory: Path = PROMPTS_DIR, lock_file: Path | None = None):
        self.prompts = {p.id: p for p in map(parse, sorted(directory.glob("*.prompt.md")))}
        self.lock_file = lock_file or directory / "prompts.lock.json"

    def get(self, prompt_id: str) -> Prompt:
        return self.prompts[prompt_id]

    def lock(self) -> dict:
        return {p.id: {"version": p.version, "sha": p.sha} for p in self.prompts.values()}

    def check(self) -> list[str]:
        """CI check: text changed but version did not, or the lock file is stale."""
        locked = json.loads(self.lock_file.read_text()) if self.lock_file.exists() else {}
        problems = []
        for pid, cur in self.lock().items():
            old = locked.get(pid)
            if old is None:
                problems.append(f"{pid}: not in lock file")
            elif old["sha"] != cur["sha"] and old["version"] == cur["version"]:
                problems.append(f"{pid}: text changed without a version bump ({cur['version']})")
            elif old != cur:
                problems.append(f"{pid}: lock file out of date")
        return problems
