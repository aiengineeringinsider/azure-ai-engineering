"""Section 14.3: model supply chain. Know exactly which weights you serve.

Catalog models deployed in Foundry come from Microsoft's registries and are governed by
the approved-models policy. Models you host yourself (Azure ML endpoints, containers)
need the same rigor as code: pin the artifact by hash, record where it came from, and
refuse formats that execute code on load. A pickle file is a program; loading an
untrusted one runs the attacker's code with your identity."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

SAFE_SUFFIXES = {".safetensors", ".onnx", ".json", ".txt", ".model", ".skops", ".gguf"}
EXECUTABLE_SUFFIXES = {".pkl", ".pickle", ".pt", ".pth", ".bin", ".joblib", ".h5", ".ckpt"}


@dataclass(frozen=True)
class Problem:
    path: str
    issue: str


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write_manifest(model_dir: Path, *, source: str, license: str) -> dict:
    files = {str(p.relative_to(model_dir)): sha256_file(p) for p in sorted(model_dir.rglob("*"))
             if p.is_file() and p.name != "manifest.json"}
    manifest = {"source": source, "license": license, "files": files}
    (model_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    return manifest


def verify(model_dir: Path, *, allow_executable: frozenset[str] = frozenset()) -> list[Problem]:
    """Every file listed and unchanged, nothing extra, no code-executing formats unless
    explicitly allowed (with a scan record) by path."""
    manifest = json.loads((model_dir / "manifest.json").read_text())
    expected: dict[str, str] = manifest["files"]
    problems = []
    present = {str(p.relative_to(model_dir)) for p in model_dir.rglob("*") if p.is_file() and p.name != "manifest.json"}
    problems += [Problem(p, "missing") for p in sorted(set(expected) - present)]
    problems += [Problem(p, "not in manifest") for p in sorted(present - set(expected))]
    for rel in sorted(present & set(expected)):
        if sha256_file(model_dir / rel) != expected[rel]:
            problems.append(Problem(rel, "hash mismatch"))
    for rel in sorted(present):
        suffix = Path(rel).suffix.lower()
        if suffix in EXECUTABLE_SUFFIXES and rel not in allow_executable:
            problems.append(Problem(rel, f"{suffix} can execute code on load; convert to safetensors or ONNX"))
        elif suffix not in SAFE_SUFFIXES | EXECUTABLE_SUFFIXES:
            problems.append(Problem(rel, f"unexpected file type {suffix or '(none)'}"))
    return problems
