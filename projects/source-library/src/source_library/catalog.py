"""Read the repository's CATALOG.md as data.

The catalog is two Markdown tables. This module only reads them. It never
adds, changes or infers a verdict: an idea without a verdict in the file has
none here either.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

VERDICTS = ("supported", "failed", "disputed", "untested", "not a claim")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_NOTE = re.compile(r"\s*\(([^)]*)\)")
_VERDICT = re.compile(r"^\s*`([^`]+)`\s*:?\s*(.*)$", re.S)


def find_catalog(start: Path | None = None) -> Path | None:
    override = os.environ.get("SAMSARA_CATALOG")
    if override:
        return Path(override)
    here = (start or Path(__file__)).resolve()
    for parent in [here, *here.parents]:
        candidate = parent / "CATALOG.md"
        if candidate.exists():
            return candidate
    return None


def _cells(line: str) -> list[str]:
    parts = re.split(r"(?<!\\)\|", line.strip())
    return [p.strip().replace("\\|", "|") for p in parts[1:-1]]


def _plain(markdown: str) -> str:
    text = _LINK.sub(r"\1", markdown)
    return re.sub(r"[*`]", "", text).strip()


def _sources(cell: str) -> list[dict]:
    """Links in a source cell, each with the note that follows it, e.g. "(live)"."""
    found = []
    matches = list(_LINK.finditer(cell))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(cell)
        note = _NOTE.match(cell[match.end():end])
        found.append(
            {"title": _plain(match.group(1)), "url": match.group(2), "read": note.group(1).strip() if note else None}
        )
    return found


def parse_catalog(markdown: str) -> list[dict]:
    ideas: list[dict] = []
    section = ""
    preamble: list[str] = []
    header: list[str] | None = None
    for line in markdown.splitlines():
        if line.startswith("## "):
            section, preamble, header = line[3:].strip(), [], None
            continue
        if not line.strip().startswith("|"):
            if not line.strip():
                header = None  # a blank line ends a table
            elif header is None:
                preamble.append(line.strip())
            continue
        cells = _cells(line)
        if header is None:
            header = [c.lower() for c in cells]
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        row = dict(zip(header, cells))
        idea = {
            "key": "",
            "number": int(row["#"]) if row.get("#", "").isdigit() else None,
            "section": section,
            "section_note": " ".join(preamble) or None,
            "ancient_side": _plain(row.get("ancient side", "")),
            "modern_side": _plain(row.get("modern side") or row.get("possible modern partner") or ""),
            "claim": _plain(row["claim"]) if row.get("claim") else None,
            "verdict": None,
            "verdict_note": None,
            "sources": _sources(row.get("source", "")),
        }
        for name, value in row.items():
            if name not in ("#", "ancient side", "modern side", "possible modern partner", "claim", "verdict", "source"):
                idea[name.replace(" ", "_")] = _plain(value)
                idea["sources"] += _sources(value)
        if row.get("verdict"):
            match = _VERDICT.match(row["verdict"])
            if match and match.group(1) in VERDICTS:
                idea["verdict"] = match.group(1)
                idea["verdict_note"] = _plain(match.group(2)) or None
            else:
                idea["verdict_note"] = _plain(row["verdict"])
        ideas.append(idea)
    unnumbered = 0
    for idea in ideas:
        if idea["number"] is not None:
            idea["key"] = str(idea["number"])
        else:
            unnumbered += 1
            idea["key"] = f"r{unnumbered}"
    return ideas


def load_catalog(path: Path | None = None) -> tuple[Path | None, list[dict]]:
    path = path or find_catalog()
    if path is None or not path.exists():
        return None, []
    return path, parse_catalog(path.read_text(encoding="utf-8"))
