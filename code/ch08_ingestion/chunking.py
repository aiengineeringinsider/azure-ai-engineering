"""Section 8.4: chunking strategies, implemented without framework dependencies.

recursive_split   - split on structure first (headings, paragraphs, sentences), then size
semantic_split    - start a new chunk where meaning shifts (embedding distance)
hierarchical_split- small child chunks for retrieval, linked to larger parent sections
All sizes are in tokens. count_tokens uses tiktoken when its encoding is available
locally and a 4-characters-per-token estimate otherwise.
"""
import hashlib
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

try:                                               # optional: exact counts when the encoding is cached
    import tiktoken
    _ENC = tiktoken.get_encoding("o200k_base")
except Exception:                                  # noqa: BLE001 - offline or not installed
    _ENC = None


def count_tokens(text: str) -> int:
    return len(_ENC.encode(text)) if _ENC else max(1, math.ceil(len(text) / 4))


@dataclass
class Chunk:
    text: str
    index: int
    section: str = ""                               # nearest heading path, e.g. "Leave > Parental"
    parent_id: str | None = None
    metadata: dict = field(default_factory=dict)

    @property
    def tokens(self) -> int:
        return count_tokens(self.text)


# ------------------------------------------------------------------ recursive
SEPARATORS = ["\n# ", "\n## ", "\n### ", "\n\n", "\n", ". ", " "]


def _split(text: str, max_tokens: int, seps: list[str]) -> list[str]:
    if count_tokens(text) <= max_tokens:
        return [text]
    if not seps:                                   # hard cut as a last resort
        step = max_tokens * 4
        return [text[i:i + step] for i in range(0, len(text), step)]
    sep, rest = seps[0], seps[1:]
    parts = text.split(sep)
    if len(parts) == 1:
        return _split(text, max_tokens, rest)
    pieces = [parts[0]] + [sep.lstrip("\n") + p if sep.startswith("\n#") else p for p in parts[1:]]
    out: list[str] = []
    buf = ""
    joiner = "\n" if sep.startswith("\n#") else sep
    for piece in pieces:
        candidate = f"{buf}{joiner}{piece}" if buf else piece
        if count_tokens(candidate) <= max_tokens:
            buf = candidate
            continue
        if buf:
            out.append(buf)
        if count_tokens(piece) > max_tokens:
            out.extend(_split(piece, max_tokens, rest))
            buf = ""
        else:
            buf = piece
    if buf:
        out.append(buf)
    return out


def recursive_split(text: str, max_tokens: int = 512, overlap_tokens: int = 64) -> list[Chunk]:
    """Respect document structure, then enforce size; add a small overlap for context."""
    raw = _merge_small([p.strip() for p in _split(text, max_tokens, SEPARATORS) if p.strip()],
                       min_tokens=max_tokens // 4, max_tokens=max_tokens)
    chunks: list[Chunk] = []
    for i, body in enumerate(raw):
        if i and overlap_tokens:
            tail = raw[i - 1][-overlap_tokens * 4:]         # approximate token overlap
            tail = tail[tail.find(" ") + 1:] if " " in tail else tail
            body = f"{tail} {body}"
        chunks.append(Chunk(text=body, index=i, section=_heading_path(text, raw[i])))
    return chunks


def _merge_small(pieces: list[str], min_tokens: int, max_tokens: int) -> list[str]:
    """Attach tiny pieces (a lone heading, a one-line intro) to the following piece."""
    out: list[str] = []
    carry = ""
    for p in pieces:
        p = f"{carry}\n\n{p}" if carry else p
        carry = ""
        if count_tokens(p) < min_tokens:
            carry = p
        else:
            out.append(p)
    if carry:
        if out and count_tokens(out[-1] + carry) <= max_tokens * 1.25:
            out[-1] = f"{out[-1]}\n\n{carry}"
        else:
            out.append(carry)
    return out


def _heading_path(doc: str, piece: str) -> str:
    """Headings that precede the piece in the document, as 'H1 > H2'."""
    pos = doc.find(piece[:80])
    path: dict[int, str] = {}
    for m in re.finditer(r"^(#{1,3}) (.+)$", doc[:max(pos, 0) + len(piece[:80])], re.M):
        level = len(m.group(1))
        path = {k: v for k, v in path.items() if k < level}
        path[level] = m.group(2).strip()
    return " > ".join(path[k] for k in sorted(path))


# ------------------------------------------------------------------ semantic
def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n{2,}", text) if s.strip()]


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / ((math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))) or 1.0)


def semantic_split(text: str, embed: Callable[[list[str]], list[list[float]]],
                   percentile: float = 0.9, max_tokens: int = 512) -> list[Chunk]:
    """Break where consecutive sentences are least similar (top `percentile` distances)."""
    sents = _sentences(text)
    if len(sents) < 3:
        return [Chunk(text=text.strip(), index=0)]
    vecs = embed(sents)                            # one batched call
    dist = [1 - _cos(vecs[i], vecs[i + 1]) for i in range(len(sents) - 1)]
    threshold = sorted(dist)[min(len(dist) - 1, int(len(dist) * percentile))]
    chunks, buf = [], [sents[0]]
    for i, d in enumerate(dist):
        nxt = sents[i + 1]
        if d >= threshold or count_tokens(" ".join(buf + [nxt])) > max_tokens:
            chunks.append(" ".join(buf))
            buf = [nxt]
        else:
            buf.append(nxt)
    chunks.append(" ".join(buf))
    return [Chunk(text=c, index=i) for i, c in enumerate(chunks)]


# ------------------------------------------------------------------ hierarchical
def hierarchical_split(markdown: str, doc_id: str, child_tokens: int = 256,
                       parent_tokens: int = 2048) -> tuple[list[Chunk], list[Chunk]]:
    """Parents = sections (by heading, capped in size); children = small chunks for retrieval.

    Retrieve children (precise matching), then send the parent to the model (full context).
    """
    parents = recursive_split(markdown, max_tokens=parent_tokens, overlap_tokens=0)
    children: list[Chunk] = []
    for p in parents:
        pid = stable_id(doc_id, "p", p.index)
        p.metadata["id"] = pid
        for c in recursive_split(p.text, max_tokens=child_tokens, overlap_tokens=32):
            c.parent_id, c.section, c.index = pid, p.section, len(children)
            children.append(c)
    return parents, children


def stable_id(*parts: object) -> str:
    """Deterministic, index-safe key: re-ingesting the same document overwrites, never duplicates."""
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:32]
