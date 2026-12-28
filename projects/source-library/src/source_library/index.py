"""Build and query a SQLite full-text index over data/passages/*.jsonl.

The index is a cache, not data: it is rebuilt from the JSONL whenever the
JSONL changes, and it is not committed.

Search ignores case and diacritics in every script, so "krsi" finds "kṛṣi"
and "ιατρικης" finds "ἰατρικῆς". SQLite's own diacritic removal does not cover
polytonic Greek, so text is folded here before it is indexed.

A word of three or more letters also matches the beginning of a longer word,
because Sanskrit writes compounds as one word ("kṛṣikarmavivecanam") and every
language here inflects. Whole-word matches are ranked first. A query in double
quotes is an exact phrase of whole words.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import os
import sqlite3
import tempfile
import unicodedata
from pathlib import Path

from .records import FIELD_ORDER

PROJECT = Path(__file__).resolve().parents[2]
SCHEMA_VERSION = "2"
_WORD = re.compile(r"\w+", re.UNICODE)
_PREFIXED = re.compile(r"(\w+)(\*?)", re.UNICODE)
FILTERS = ("tradition", "language", "source_id", "work_id", "kind")


class UnknownFilterValue(ValueError):
    """A filter named something the dataset does not have. Lists what it has."""



def fold(text: str) -> str:
    """Lower-case and strip diacritics. Not length-preserving."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def fold_with_map(text: str) -> tuple[str, list[int]]:
    """Folded text plus, for each folded character, its index in `text`."""
    out: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        folded = fold(char)
        out.append(folded)
        positions.extend([index] * len(folded))
    return "".join(out), positions


def query_terms(query: str) -> list[str]:
    """Folded words of a query, without any trailing '*'."""
    return _WORD.findall(fold(query))


MIN_PREFIX = 3  # shorter words match whole words only: "a*" would match almost everything


def _fts_terms(query: str, beginnings: bool) -> list[str]:
    """Each word quoted for FTS5. A trailing '*' makes it a prefix match, and so
    does `beginnings` for words long enough to be worth it."""
    return [
        f'"{match.group(1)}"'
        + ("*" if match.group(2) or (beginnings and len(match.group(1)) >= MIN_PREFIX) else "")
        for match in _PREFIXED.finditer(fold(query))
    ]


def fts_query(query: str, match: str = "all", beginnings: bool = False) -> str | None:
    """Turn free text into a safe FTS5 expression. Operators are not passed on.

    With `beginnings`, each word also matches the start of a longer word.
    """
    query = query.strip()
    if len(query) > 1 and query[0] == query[-1] == '"':
        terms = query_terms(query)
        return '"' + " ".join(terms) + '"' if terms else None
    terms = _fts_terms(query, beginnings)
    if not terms:
        return None
    return (" OR " if match == "any" else " AND ").join(terms)


def snippet(text: str, terms: list[str], width: int = 240) -> str:
    """A window of the original text around the first matching term.

    A place where the term is a whole word is preferred to one where it only
    begins a longer word, so the snippet shows what made the passage rank.
    """
    folded, positions = fold_with_map(text)
    hits: list[int] = []
    for pattern in (r"\b{}\b", r"\b{}", r"{}"):
        found = [re.search(pattern.format(re.escape(term)), folded) for term in terms]
        hits = [m.start() for m in found if m]
        if hits:
            break
    if not hits:
        return text[:width] + ("…" if len(text) > width else "")
    centre = positions[min(hits)]
    start = max(0, centre - width // 3)
    end = min(len(text), start + width)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def fingerprint(data_dir: Path) -> str:
    digest = hashlib.sha256(SCHEMA_VERSION.encode())
    for path in sorted((data_dir / "passages").rglob("*.jsonl")):
        digest.update(str(path.relative_to(data_dir)).encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def build(data_dir: Path, db_path: Path) -> int:
    """(Re)build the index. Returns the number of passages indexed."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # A name of its own for every build: two servers that start at the same
    # moment must not write to, or delete, each other's half-built file.
    handle, name = tempfile.mkstemp(prefix=db_path.name + ".", suffix=".building", dir=db_path.parent)
    os.close(handle)
    temporary = Path(name)
    try:
        count = _build_into(data_dir, temporary)
        temporary.replace(db_path)
    finally:
        temporary.unlink(missing_ok=True)
    return count


def _build_into(data_dir: Path, temporary: Path) -> int:
    db = sqlite3.connect(temporary)
    columns = [c for c in FIELD_ORDER if c != "id"]
    db.execute(
        "CREATE TABLE passages (seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, "
        + ", ".join(f"{c} TEXT" for c in columns)
        + ")"
    )
    db.execute("CREATE TABLE topics (seq INTEGER, topic TEXT)")
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    # One row per work: what a person might type to name it, folded.
    db.execute("CREATE TABLE works (source_id TEXT, work_id TEXT, tradition TEXT, names TEXT)")
    names: dict[tuple, list[str]] = {}
    db.execute(
        "CREATE VIRTUAL TABLE passages_fts USING fts5("
        "text, heading, tokenize='unicode61', content='', contentless_delete=0)"
    )
    count = 0
    for path in sorted((data_dir / "passages").rglob("*.jsonl")):
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                record = json.loads(line)
                count += 1
                values = [record["id"]] + [
                    json.dumps(record[c], ensure_ascii=False) if c == "topics" else record[c]
                    for c in columns
                ]
                db.execute(
                    f"INSERT INTO passages VALUES (?, {', '.join('?' * len(values))})",
                    [count] + values,
                )
                db.executemany(
                    "INSERT INTO topics VALUES (?, ?)", [(count, t) for t in record["topics"]]
                )
                known = names.setdefault(
                    (record["source_id"], record["work_id"], record["tradition"]), [record["work_id"]]
                )
                for value in (record["work"], record["author"]):
                    if value and value not in known:
                        known.append(value)
                heading = " ".join(
                    str(v) for v in (record["work"], record["author"], record["ref"]) if v
                )
                db.execute(
                    "INSERT INTO passages_fts (rowid, text, heading) VALUES (?, ?, ?)",
                    (count, fold(record["text"]), fold(heading)),
                )
    db.executemany(
        "INSERT INTO works VALUES (?, ?, ?, ?)",
        [(*key, fold(" | ".join(values))) for key, values in names.items()],
    )
    for column in ("source_id", "work_id", "tradition", "language"):
        db.execute(f"CREATE INDEX idx_{column} ON passages ({column})")
    db.execute("CREATE INDEX idx_topic ON topics (topic)")
    db.execute("INSERT INTO meta VALUES ('fingerprint', ?)", (fingerprint(data_dir),))
    db.commit()
    db.close()
    return count


def open_index(data_dir: Path, db_path: Path | None = None) -> sqlite3.Connection:
    """Open the index read-only, building it first if it is missing or stale."""
    db_path = db_path or data_dir / "index.sqlite"
    stale = True
    if db_path.exists():
        try:
            probe = sqlite3.connect(db_path)
            try:
                row = probe.execute("SELECT value FROM meta WHERE key='fingerprint'").fetchone()
            finally:
                probe.close()
            stale = not row or row[0] != fingerprint(data_dir)
        except sqlite3.DatabaseError:
            stale = True
    if stale:
        build(data_dir, db_path)
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)
    db.row_factory = sqlite3.Row
    return db


def row_to_record(row: sqlite3.Row) -> dict:
    record = {key: row[key] for key in FIELD_ORDER}
    record["topics"] = json.loads(record["topics"])
    return record


def resolve_traditions(db: sqlite3.Connection, value: str) -> list[str]:
    """Traditions a person means by `value`, ignoring case and diacritics.

    "indian" names both "Indian (Sanskrit)" and "Indian Buddhist (Pali)";
    "pali" names the second only. A word may be cut short ("rom" is Roman).
    """
    wanted = query_terms(value)
    every = [row[0] for row in db.execute("SELECT DISTINCT tradition FROM works ORDER BY tradition")]
    found = [
        t
        for t in every
        if wanted and all(any(part.startswith(word) for part in query_terms(t)) for word in wanted)
    ]
    if not found:
        raise UnknownFilterValue(f"No tradition matches '{value}'. The dataset has: {', '.join(every)}.")
    return found


def resolve_works(db: sqlite3.Connection, value: str) -> list[str]:
    """work_ids a person means by `value`: a work_id, or words from a title or
    an author's name, ignoring case and diacritics ("susruta", "Vitruvius")."""
    rows = db.execute("SELECT work_id, names FROM works ORDER BY work_id").fetchall()
    exact = [row[0] for row in rows if row[0] == value.strip()]
    if exact:
        return exact
    wanted = query_terms(value)
    found = [row[0] for row in rows if wanted and all(word in row[1] for word in wanted)]
    if not found:
        raise UnknownFilterValue(
            f"No work matches '{value}'. Use list_works to see them. The work_ids are: "
            + ", ".join(sorted({row[0] for row in rows}))
            + "."
        )
    return sorted(set(found))


def search(
    db: sqlite3.Connection,
    query: str,
    *,
    match: str = "all",
    topic: str | None = None,
    work: str | None = None,
    limit: int = 10,
    offset: int = 0,
    **filters: str | None,
) -> tuple[int, list[tuple[dict, float]]]:
    """Returns (total matches, [(record, rank)]). Lower rank is a better match.

    Passages that hold the query's words as whole words come first; passages
    where a word only begins a longer word follow. Each record gets a
    `whole_word` flag saying which of the two it is.
    """
    whole = fts_query(query, match)
    expression = fts_query(query, match, beginnings=True)
    if expression is None:
        return 0, []
    where = ["passages_fts MATCH ?"]
    params: list = [expression]
    for key, value in filters.items():
        if key not in FILTERS:
            raise ValueError(f"unknown filter {key}")
        if not value:
            continue
        if key == "tradition":
            names = resolve_traditions(db, value)
            where.append(f"p.tradition IN ({', '.join('?' * len(names))})")
            params.extend(names)
        else:
            where.append(f"p.{key} = ?")
            params.append(value)
    if work:
        ids = resolve_works(db, work)
        where.append(f"p.work_id IN ({', '.join('?' * len(ids))})")
        params.extend(ids)
    if topic:
        where.append("p.seq IN (SELECT seq FROM topics WHERE topic = ?)")
        params.append(topic)
    base = "FROM passages_fts JOIN passages p ON p.seq = passages_fts.rowid WHERE " + " AND ".join(where)
    total = db.execute("SELECT count(*) " + base, params).fetchone()[0]
    rows = db.execute(
        "SELECT p.*, bm25(passages_fts, 1.0, 4.0) AS rank, "
        "p.seq IN (SELECT rowid FROM passages_fts WHERE passages_fts MATCH ?) AS whole_word "
        + base
        + " ORDER BY whole_word DESC, rank, p.seq LIMIT ? OFFSET ?",
        [whole] + params + [limit, offset],
    ).fetchall()
    return total, [({**row_to_record(row), "whole_word": bool(row["whole_word"])}, row["rank"]) for row in rows]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the full-text index, or search it.")
    parser.add_argument("--data", type=Path, default=PROJECT / "data")
    parser.add_argument("query", nargs="*", help="search words; omit to only build")
    args = parser.parse_args(argv)
    count = build(args.data, args.data / "index.sqlite")
    print(f"indexed {count} passages into {args.data / 'index.sqlite'}")
    if args.query:
        db = open_index(args.data)
        terms = query_terms(" ".join(args.query))
        total, hits = search(db, " ".join(args.query))
        print(f"{total} matches")
        for record, _rank in hits:
            print(f"\n{record['id']}\n  {snippet(record['text'], terms)!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
