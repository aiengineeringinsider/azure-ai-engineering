"""Section 15.4: verify certification exams against the Microsoft Learn Catalog API.

Exams change every year: in 2026 AI-102 retired for AI-103, AI-900 for AI-901, DP-100 for
AI-300, AZ-204 for AI-200, and AZ-500 for SC-500. Never plan from a blog post or a book,
including this one. The public catalog API lists current exams and certifications without
authentication; an exam that is missing from it is retired or not yet released.

    python -m ch15_capstone.certs AI-901 AI-103 AI-200 AI-300 SC-500 AZ-305
"""
from __future__ import annotations

import json
import sys
from collections.abc import Callable
from urllib.request import urlopen

CATALOG = "https://learn.microsoft.com/api/catalog/?type=exams,certifications&locale=en-us"


def fetch(url: str = CATALOG) -> dict:  # pragma: no cover - network
    with urlopen(url, timeout=30) as r:
        return json.load(r)


def check(exam_ids: list[str], get: Callable[[], dict] = fetch) -> list[dict]:
    """For each exam number: whether it is listed, its title and URL, and the certifications
    that include it (by exam uid)."""
    data = get()
    exams = {e.get("display_name", "").upper(): e for e in data.get("exams", [])}
    certs = data.get("certifications", [])
    out = []
    for exam_id in exam_ids:
        e = exams.get(exam_id.upper())
        if e is None:
            out.append({"exam": exam_id, "listed": False})
            continue
        leads_to = [c["title"] for c in certs if e["uid"] in (c.get("exams") or [])]
        out.append({"exam": exam_id, "listed": True, "title": e.get("title", ""), "url": e.get("url", ""),
                    "certifications": leads_to})
    return out


if __name__ == "__main__":  # pragma: no cover
    for row in check(sys.argv[1:] or ["AI-901", "AI-103", "AI-200", "AI-300", "SC-500"]):
        status = "listed" if row["listed"] else "NOT LISTED (retired or not released)"
        print(f"{row['exam']:<8} {status:<10} {row.get('title', '')}  {', '.join(row.get('certifications', []))}")
