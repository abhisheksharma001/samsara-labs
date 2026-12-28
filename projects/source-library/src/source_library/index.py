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

Three ways to match (`match`):

  best  passages that hold every word come first, exactly as with "all"; after
        them come passages that hold some of the words, most words first.
        Function words ("what", "the", "der") do not count. The default,
        because a question typed as a sentence finds nothing with "all".
        eval/questions.json and evaluate.py measure the difference.
  all   every word must occur.
  any   one word is enough; ranked by relevance alone.

A query is at most MAX_QUERY_CHARS characters, and a filter value the dataset
does not have is an error that lists what it has (UnknownFilterValue).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import os
import sqlite3
import sys
import tempfile
import unicodedata
from pathlib import Path

from .records import FIELD_ORDER

PROJECT = Path(__file__).resolve().parents[2]
SCHEMA_VERSION = "2"
_WORD = re.compile(r"\w+", re.UNICODE)
_PREFIXED = re.compile(r"(\w+)(\*?)", re.UNICODE)
FILTERS = ("tradition", "language", "source_id", "work_id", "kind")
MATCH_MODES = ("best", "all", "any")
BEST_WORDS = 24  # match="best" ranks by the first this many different words of a query
# SQLite's time for a query grows with the square of the times a word is
# repeated, and with the number of passages that hold the word. On 24,301
# passages, measured 2026-12-28: "water" (in 296 passages) typed 3,000 times took
# 10 s, and "the" (in 3,847) typed 250 times, which is 999 characters, took 9 s.
# So a query has a length limit, and fts_query asks a repeated word once.
MAX_QUERY_CHARS = 1000
LISTED = 150  # an error names at most this many of the values the dataset has


class UnknownFilterValue(ValueError):
    """A filter named something the dataset does not have. Lists what it has."""


class QueryTooLong(ValueError):
    """The query has more than MAX_QUERY_CHARS characters."""


def _shown(value: str, most: int = 60) -> str:
    """A caller's value as an error repeats it: its beginning is enough."""
    return value if len(value) <= most else value[:most] + "…"


def _listed(values: list[str]) -> str:
    more = len(values) - LISTED
    return ", ".join(values[:LISTED]) + (f" and {more} more" if more > 0 else "")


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

# Words that name no subject: the articles, pronouns, prepositions, conjunctions,
# auxiliary verbs and question words of English and German, the two languages
# the translations here are in and questions are asked in. match="best" does
# not rank by them. A word that is a function word in one language and an
# ordinary word of the other in this dataset is not listed, so it always
# counts: German "die", "man", "war" (English: die, man, war) and English
# "after" (German "After", the anus, in the medical papyri).
STOP_WORDS = frozenset(
    """
    a about above again against all also am an and any are as at be because been before being
    below between both but by can could did do does doing down during each few for from further
    had has have having he her here hers herself him himself his how i if in into is it its
    itself just may me might more most must my myself no nor not of off on once only or other
    our ours ourselves out over own same shall she should so some such than that the their
    theirs them themselves then there these they this those through to too under until up upon
    very was we were what when where whether which while who whom whose why will with within
    without would you your yours yourself yourselves

    aber alle allem allen aller alles als am an auch auf aus bei beim bis bist da damit dann das
    dass dein deine dem den denn der deren des dessen dich dir doch dort du durch ein eine einem
    einen einer eines er es etwas euch euer fur gegen gewesen habe haben hat hatte hatten hier
    hinter ich ihm ihn ihnen ihr ihre ihrem ihren ihrer ihres im indem ins ist jede jedem jeden
    jeder jedes jene jenem jenen jener jenes kann kein keine keinem keinen keiner keines konnen
    konnte mein meine mich mir mit muss musste nach nicht nichts noch nur ob oder ohne sehr sein
    seine seinem seinen seiner seines selbst sich sie sind solche soll sollen sollte sondern
    sonst uber um und uns unser unter viel vom von vor wahrend waren warum weil welche welchem
    welchen welcher welches wem wen wenn wer werde werden wie wieder wir wird wo wobei wodurch
    womit woraus wurde wurden zu zum zur zwar zwischen
    """.split()
)


def is_phrase(query: str) -> bool:
    """A query wrapped in double quotes: an exact phrase of whole words."""
    query = query.strip()
    return len(query) > 1 and query[0] == query[-1] == '"'


def counted_words(query: str) -> tuple[list[str], list[str]]:
    """(the words match="best" ranks by, the words it leaves out), folded.

    Left out are function words, single letters and whatever follows the
    first BEST_WORDS different words. A query made only of such words is
    ranked by all of them.
    """
    words = list(dict.fromkeys(query_terms(query)))
    counted = [word for word in words if word not in STOP_WORDS and len(word) > 1] or words
    counted = counted[:BEST_WORDS]
    return counted, [word for word in words if word not in counted]


def _word_expressions(query: str) -> dict[str, str]:
    """Each different word of a query as its own FTS5 expression, beginnings included."""
    out: dict[str, str] = {}
    for found in _PREFIXED.finditer(fold(query)):
        word, star = found.group(1), found.group(2)
        prefix = bool(star) or len(word) >= MIN_PREFIX or out.get(word, "").endswith("*")
        out[word] = f'"{word}"' + ("*" if prefix else "")
    return out


def words_nowhere(db: sqlite3.Connection, words: list[str], query: str = "") -> list[str]:
    """Those of `words` that no passage holds, not even as the beginning of a word."""
    expressions = _word_expressions(query or " ".join(words))
    return [
        word
        for word in words
        if not db.execute(
            "SELECT 1 FROM passages_fts WHERE passages_fts MATCH ? LIMIT 1",
            (expressions.get(word, f'"{word}"'),),
        ).fetchone()
    ]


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
    if is_phrase(query):
        terms = query_terms(query)
        return '"' + " ".join(terms) + '"' if terms else None
    terms = list(dict.fromkeys(_fts_terms(query, beginnings)))  # a word typed twice is asked once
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
        raise UnknownFilterValue(f"No tradition matches '{_shown(value)}'. The dataset has: {_listed(every)}.")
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
            f"No work matches '{_shown(value)}'. Use list_works to see them. The work_ids are: "
            + _listed(sorted({row[0] for row in rows}))
            + "."
        )
    return sorted(set(found))


EXACT_FILTERS = ("language", "source_id", "work_id", "kind", "topic")


def resolve_value(db: sqlite3.Connection, column: str, value: str) -> str:
    """`value` as the dataset writes it in `column`, ignoring case and diacritics.

    For the filters that take one exact value: a language code, a source_id, a
    work_id, a kind or a topic. A value the dataset does not have raises
    UnknownFilterValue, because an empty result would say "the library holds
    nothing on this" when the truth is "no such language".
    """
    if column not in EXACT_FILTERS:
        raise ValueError(f"unknown filter {column}")
    table = "topics" if column == "topic" else "passages"
    every = [row[0] for row in db.execute(f"SELECT DISTINCT {column} FROM {table} ORDER BY {column}")]
    wanted = fold(value.strip())
    for known in every:
        if fold(known) == wanted:
            return known
    if column == "work_id":
        try:
            names = resolve_works(db, value)
        except UnknownFilterValue:
            names = []
        if names:
            raise UnknownFilterValue(
                f"No passage has the work_id '{_shown(value)}'. work_id is exact; a name goes in "
                f"the work filter: work='{_shown(value)}' finds: {_listed(names)}."
            )
    raise UnknownFilterValue(
        f"No passage has the {column} '{_shown(value)}'. The dataset has: {_listed(every)}."
    )


def search(
    db: sqlite3.Connection,
    query: str,
    *,
    match: str = "best",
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

    With match="best" passages that hold every word come first, in the order
    match="all" gives them, and passages that hold only some of the words
    follow, those with more of the counted words first (see counted_words).
    Each record then also gets `every_word`, `words_found` and
    `words_missing`. The total counts every passage with at least one counted
    word. One word alone, or a phrase in quotes, is the same search as "all".

    Raises QueryTooLong for a query of more than MAX_QUERY_CHARS characters and
    UnknownFilterValue for a filter value the dataset does not have.
    """
    if match not in MATCH_MODES:
        raise ValueError(f"match must be one of: {', '.join(MATCH_MODES)}")
    if len(query) > MAX_QUERY_CHARS:
        raise QueryTooLong(
            f"The query is {len(query):,} characters long; the limit is {MAX_QUERY_CHARS:,}. "
            "Search with the few words that matter, or with one short phrase in double quotes."
        )
    counted: list[str] = []
    held: list[str] = []
    if match == "best":
        counted, _left_out = counted_words(query)
        if is_phrase(query) or len(set(query_terms(query))) < 2:
            match, counted = "all", []
    if match == "best":
        each = _word_expressions(query)
        nowhere = words_nowhere(db, counted, query)
        held = [word for word in counted if word not in nowhere]
        expression = " OR ".join(each[word] for word in held) or None
        whole = fts_query(query, "all")
    else:
        expression = fts_query(query, match, beginnings=True)
        whole = fts_query(query, match)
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
            params.append(resolve_value(db, key, value))
    if work:
        ids = resolve_works(db, work)
        where.append(f"p.work_id IN ({', '.join('?' * len(ids))})")
        params.extend(ids)
    if topic:
        where.append("p.seq IN (SELECT seq FROM topics WHERE topic = ?)")
        params.append(resolve_value(db, "topic", topic))
    base = "FROM passages_fts JOIN passages p ON p.seq = passages_fts.rowid WHERE " + " AND ".join(where)
    total = db.execute("SELECT count(*) " + base, params).fetchone()[0]
    holds = "p.seq IN (SELECT rowid FROM passages_fts WHERE passages_fts MATCH ?)"
    columns = f"SELECT p.*, bm25(passages_fts, 1.0, 4.0) AS rank, {holds} AS whole_word"
    first: list = [whole]
    order = "whole_word DESC, rank, p.seq"
    if match == "best":
        columns += f", {holds} AS every_word" + "".join(f", {holds} AS w{n}" for n in range(len(held)))
        first += [fts_query(query, "all", beginnings=True)] + [each[word] for word in held]
        order = (
            "every_word DESC, whole_word DESC, "
            + " + ".join(f"w{n}" for n in range(len(held)))
            + " DESC, rank, p.seq"
        )
    rows = db.execute(
        f"{columns} {base} ORDER BY {order} LIMIT ? OFFSET ?", first + params + [limit, offset]
    ).fetchall()
    hits = []
    for row in rows:
        record = {**row_to_record(row), "whole_word": bool(row["whole_word"])}
        if match == "best":
            found = [word for n, word in enumerate(held) if row[f"w{n}"]]
            record["every_word"] = bool(row["every_word"])
            record["words_found"] = found
            record["words_missing"] = [word for word in counted if word not in found]
        elif match == "all":
            record["every_word"] = True
        hits.append((record, row["rank"]))
    return total, hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the full-text index, or search it.")
    parser.add_argument("--data", type=Path, default=PROJECT / "data")
    parser.add_argument("query", nargs="*", help="search words; omit to only build")
    parser.add_argument("--match", choices=MATCH_MODES, default="best", help="default: best")
    args = parser.parse_args(argv)
    count = build(args.data, args.data / "index.sqlite")
    print(f"indexed {count} passages into {args.data / 'index.sqlite'}")
    if args.query:
        db = open_index(args.data)
        terms = query_terms(" ".join(args.query))
        try:
            total, hits = search(db, " ".join(args.query), match=args.match)
        except QueryTooLong as error:
            print(error, file=sys.stderr)
            return 2
        print(f"{total} matches")
        for record, _rank in hits:
            some = "" if record.get("every_word", True) else f"  (holds: {' '.join(record['words_found'])})"
            print(f"\n{record['id']}{some}\n  {snippet(record['text'], terms)!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
