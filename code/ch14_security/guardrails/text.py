"""Section 14.4, layer 1: input validation before any model sees the text.

Attackers hide instructions in characters people cannot see: Unicode tag characters
(the 'ASCII smuggling' trick), zero-width joiners, and bidirectional overrides that
reorder what a reviewer reads. Normalize, reveal, and bound the input first; the
classifiers that come later then see the same text the model would."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

TAG_BLOCK = range(0xE0000, 0xE0080)                       # invisible copies of ASCII
INVISIBLE = {0x200B, 0x200C, 0x200D, 0x2060, 0x2061, 0x2062, 0x2063, 0x2064, 0xFEFF}
BIDI = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))
LONG_BASE64 = re.compile(r"[A-Za-z0-9+/]{120,}={0,2}")


@dataclass
class Cleaned:
    text: str
    findings: list[str] = field(default_factory=list)

    @property
    def suspicious(self) -> bool:
        return any(f.startswith(("hidden_text", "bidi")) for f in self.findings)


def clean_text(text: str, *, max_chars: int = 8000) -> Cleaned:
    findings: list[str] = []
    hidden = "".join(chr(ord(c) - 0xE0000) for c in text if ord(c) in TAG_BLOCK)
    if hidden.strip():
        findings.append(f"hidden_text: {hidden[:80]!r}")
    if any(ord(c) in BIDI for c in text):
        findings.append("bidi_override")
    kept = "".join(c for c in text if ord(c) not in TAG_BLOCK and ord(c) not in INVISIBLE and ord(c) not in BIDI)
    if len(kept) != len(text) and not hidden:
        findings.append("invisible_characters_removed")
    kept = unicodedata.normalize("NFKC", kept)              # fullwidth and compatibility forms -> plain
    if LONG_BASE64.search(kept):
        findings.append("encoded_blob")                     # not blocked: logged and sent to the shield
    if len(kept) > max_chars:
        findings.append(f"truncated_from_{len(kept)}")
        kept = kept[:max_chars]
    return Cleaned(kept, findings)
