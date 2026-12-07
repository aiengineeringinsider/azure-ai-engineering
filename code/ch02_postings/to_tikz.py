"""Render heatmap.csv as a TikZ figure for a LaTeX report or portfolio README.

Usage: python -m ch02_postings.to_tikz out/heatmap.csv > heatmap.tex
Cells: 2 = required (dark), 1 = preferred (light), 0 = absent (white).
"""
import csv
import sys

from ch02_postings.taxonomy import SKILL_BY_KEY

COLOURS = {0: "white", 1: "aiAzure!30", 2: "aiAzure!85"}


def render(path: str) -> str:
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    header, body = rows[0][1:], [r for r in rows[1:] if any(v != "0" for v in r[1:])]
    out = [r"\begin{tikzpicture}[x=1.15cm, y=0.36cm, font=\sffamily\scriptsize]"]
    for j, name in enumerate(header):
        out.append(rf"\node[anchor=south west, rotate=35] at ({j + 0.1}, 0.2) {{{name.replace('_', ' ')}}};")
    for i, row in enumerate(body):
        y = -(i + 1)
        label = SKILL_BY_KEY[row[0]].label.replace("&", r"\&")
        out.append(rf"\node[anchor=east] at (-0.1, {y + 0.5}) {{{label}}};")
        for j, v in enumerate(row[1:]):
            out.append(rf"\filldraw[fill={COLOURS[int(v)]}, draw=aiGrayMd] ({j}, {y}) rectangle ({j + 1}, {y + 1});")
    out.append(r"\end{tikzpicture}")
    return "\n".join(out)


if __name__ == "__main__":
    print(render(sys.argv[1]))
