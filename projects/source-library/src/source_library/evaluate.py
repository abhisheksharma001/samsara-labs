"""Measure the search against eval/questions.json, a hand-made set of questions.

    python -m source_library.evaluate              # hit rates, development and held-out half
    python -m source_library.evaluate --misses     # also list the questions that found nothing

Each question is put to the search twice, as the sentence and as keywords, with
no filter. A hit at 5 means one of the passages listed for the question is among
the first five results. Nothing here is a judgement by a model: the expected
passages were chosen by a person reading the data, and a passage that answers a
question without being listed counts as a miss.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from .index import MATCH_MODES, open_index, search

PROJECT = Path(__file__).resolve().parents[2]
QUESTIONS = PROJECT / "eval" / "questions.json"
FORMS = ("question", "keywords")
HALVES = ("development", "held-out")
DEPTH = 10


def load_questions(path: Path | None = None) -> list[dict]:
    return json.loads((path or QUESTIONS).read_text("utf-8"))["questions"]


def first_hit(db: sqlite3.Connection, query: str, expected: list[str], match: str) -> int | None:
    """Position (from 1) of the first expected passage in the first DEPTH results."""
    _total, hits = search(db, query, match=match, limit=DEPTH)
    for position, (record, _rank) in enumerate(hits, 1):
        if record["id"] in expected:
            return position
    return None


def measure(db: sqlite3.Connection, questions: list[dict], match: str) -> list[dict]:
    """One row per question and form: where the first expected passage came."""
    return [
        {
            "n": question["n"],
            "half": question["half"],
            "group": question["group"],
            "form": form,
            "query": question[form],
            "position": first_hit(db, question[form], question["expected"], match),
        }
        for question in questions
        for form in FORMS
    ]


def hit_rate(rows: list[dict], at: int) -> tuple[int, int]:
    """(hits, tries): tries where an expected passage is among the first `at` results."""
    return sum(1 for row in rows if row["position"] and row["position"] <= at), len(rows)


def table(results: dict[str, list[dict]]) -> str:
    """Hit rates at 5 and 10 for each way of matching, by half, form and group."""
    lines = []
    groups = list(dict.fromkeys(row["group"] for rows in results.values() for row in rows))
    for half in HALVES:
        lines.append(f"{half} half")
        slices = [("as a sentence", "form", "question"), ("as keywords", "form", "keywords"), ("both", None, None)]
        slices += [(f"  {group}", "group", group) for group in groups]
        for label, key, value in slices:
            cells = []
            for match, rows in results.items():
                chosen = [row for row in rows if row["half"] == half and (key is None or row[key] == value)]
                (five, tries), (ten, _) = hit_rate(chosen, 5), hit_rate(chosen, 10)
                cells.append(f"{match}: {five:>2}/{tries} at 5, {ten:>2}/{tries} at 10")
            lines.append(f"  {label:<18} " + "   ".join(cells))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hit rates of the search on eval/questions.json.")
    parser.add_argument("--data", type=Path, default=PROJECT / "data")
    parser.add_argument("--questions", type=Path, default=QUESTIONS)
    parser.add_argument("--match", nargs="+", choices=MATCH_MODES, default=["all", "best"])
    parser.add_argument("--misses", action="store_true", help="list tries with no expected passage in ten")
    args = parser.parse_args(argv)
    questions = load_questions(args.questions)
    db = open_index(args.data)
    try:
        results = {match: measure(db, questions, match) for match in args.match}
    finally:
        db.close()
    print(f"{len(questions)} questions, each asked as a sentence and as keywords; first {DEPTH} results read")
    print(table(results))
    if args.misses:
        for match, rows in results.items():
            print(f"\nno expected passage in the first {DEPTH} with match={match}:")
            for row in rows:
                if not row["position"]:
                    print(f"  {row['n']:>3} {row['half']:<11} {row['query']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
