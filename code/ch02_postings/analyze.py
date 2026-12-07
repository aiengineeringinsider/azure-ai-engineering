"""Tag job postings and build a requirements heatmap and gap analysis.

Input : a folder of postings as .txt files. The first line is the title.
        Lines after a line that starts with "Preferred" or "Nice to have"
        are treated as preferred skills; everything else is required.
        A self-assessment CSV (skill,level) with levels 0-3.
Output: heatmap.csv (skill x posting, 2 = required, 1 = preferred),
        gaps.csv (skill, demand, level, gap, chapter) sorted by gap.

Usage : python -m ch02_postings.analyze postings/ self_assessment.csv out/
"""
import csv
import sys
from dataclasses import dataclass
from pathlib import Path

from ch02_postings.taxonomy import SKILLS

PREFERRED_MARKERS = ("preferred", "nice to have", "bonus", "plus:")


@dataclass
class Posting:
    name: str
    title: str
    required: str
    preferred: str


def parse_posting(name: str, text: str) -> Posting:
    lines = [ln.rstrip() for ln in text.strip().splitlines()]
    title = lines[0] if lines else name
    required, preferred, in_pref = [], [], False
    for ln in lines[1:]:
        if ln.strip().lower().startswith(PREFERRED_MARKERS):
            in_pref = True
        (preferred if in_pref else required).append(ln)
    return Posting(name, title, "\n".join(required), "\n".join(preferred))


def tag(posting: Posting) -> dict[str, int]:
    """2 = required, 1 = preferred only, 0 = absent."""
    out = {}
    for s in SKILLS:
        if s.matches(posting.required) or s.matches(posting.title):
            out[s.key] = 2
        elif s.matches(posting.preferred):
            out[s.key] = 1
        else:
            out[s.key] = 0
    return out


def demand_scores(tags: list[dict[str, int]]) -> dict[str, float]:
    """Share of postings that require (weight 1.0) or prefer (0.5) each skill."""
    n = max(len(tags), 1)
    return {s.key: round(sum({2: 1.0, 1: 0.5}.get(t[s.key], 0) for t in tags) / n, 3)
            for s in SKILLS}


def gap_analysis(demand: dict[str, float], levels: dict[str, int]) -> list[dict]:
    """gap = demand x (3 - level): high demand and low skill float to the top."""
    rows = []
    for s in SKILLS:
        level = max(0, min(3, int(levels.get(s.key, 0))))
        rows.append({"skill": s.key, "label": s.label, "chapter": s.chapter,
                     "demand": demand[s.key], "level": level,
                     "gap": round(demand[s.key] * (3 - level), 2)})
    return sorted(rows, key=lambda r: (-r["gap"], r["chapter"]))


def main(postings_dir: str, assessment_csv: str, out_dir: str) -> None:
    postings = [parse_posting(p.stem, p.read_text(encoding="utf-8"))
                for p in sorted(Path(postings_dir).glob("*.txt"))]
    tags = [tag(p) for p in postings]
    with open(assessment_csv, newline="", encoding="utf-8") as f:
        levels = {r["skill"]: int(r["level"]) for r in csv.DictReader(f)}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "heatmap.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["skill"] + [p.name for p in postings])
        for s in SKILLS:
            w.writerow([s.key] + [t[s.key] for t in tags])
    rows = gap_analysis(demand_scores(tags), levels)
    with open(out / "gaps.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"{len(postings)} postings tagged; top gaps:")
    for r in rows[:8]:
        print(f"  ch{r['chapter']:>2}  {r['label']:<42} demand={r['demand']:.2f} "
              f"level={r['level']} gap={r['gap']:.2f}")


if __name__ == "__main__":
    main(*sys.argv[1:4])
