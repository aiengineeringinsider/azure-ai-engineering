"""Section 13.4: decide which gates a change needs from the files it touches.

Running every check on every change is slow and expensive (judge models cost money);
running too few lets a prompt edit ship untested. The rules are explicit, reviewed,
and tested, and anything unmatched falls back to the full set."""
import fnmatch
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    pattern: str
    gates: frozenset[str]


ALL = frozenset({"unit", "lint", "prompt-lock", "eval-fast", "eval-full", "iac-plan", "image", "canary-long"})
RULES = [                                   # first match wins: specific rules before general ones
    Rule("code/ch12_observability/prompts/*", frozenset({"prompt-lock", "eval-full", "image"})),
    Rule("docs/*", frozenset()),
    Rule("*.md", frozenset()),
    Rule("code/ch09_rag/prompting.py", frozenset({"unit", "eval-full", "image"})),
    Rule("code/ch09_rag/evaluation/golden.jsonl", frozenset({"eval-full"})),
    Rule("code/ch13_delivery/terraform/envs/*.tfvars", frozenset({"iac-plan", "eval-full", "canary-long"})),
    Rule("code/ch13_delivery/terraform/*", frozenset({"iac-plan"})),
    Rule("code/*.py", frozenset({"unit", "lint", "eval-fast", "image"})),
    Rule("code/*requirements*.txt", frozenset({"unit", "eval-fast", "image"})),
    Rule("code/*Dockerfile", frozenset({"image", "eval-fast"})),
    Rule(".github/*", frozenset({"lint"})),
]


def gates_for(paths: list[str]) -> set[str]:
    """Union of the gates of the first matching rule for each path; unknown files get ALL.
    A tfvars change can swap the model deployment, so it needs the full evaluation and a
    longer canary even though no code changed."""
    out: set[str] = set()
    for path in paths:
        rule = next((r for r in RULES if fnmatch.fnmatch(path, r.pattern)), None)
        out |= set(ALL if rule is None else rule.gates)
    return out


def changed_files(base: str) -> list[str]:
    diff = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], check=True, capture_output=True, text=True)
    return [p for p in diff.stdout.splitlines() if p]


if __name__ == "__main__":
    gates = gates_for(changed_files(sys.argv[1] if len(sys.argv) > 1 else "origin/main"))
    for g in sorted(ALL):                   # GitHub Actions step outputs: unit=true, ...
        print(f"{g}={'true' if g in gates else 'false'}")
