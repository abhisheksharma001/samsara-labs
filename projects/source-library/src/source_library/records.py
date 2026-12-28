"""The record every adapter produces, and the rules that keep output stable."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field

# Licences whose terms allow the text to be redistributed in this repository.
# Anything else, or no statement at all, is skipped and reported.
PERMITTED_LICENSES = {
    "Public Domain": "https://creativecommons.org/publicdomain/mark/1.0/",
    "CC0 1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "CC BY 3.0": "https://creativecommons.org/licenses/by/3.0/",
    "CC BY 4.0": "https://creativecommons.org/licenses/by/4.0/",
    "CC BY-SA 3.0": "https://creativecommons.org/licenses/by-sa/3.0/",
    "CC BY-SA 4.0": "https://creativecommons.org/licenses/by-sa/4.0/",
}

_LICENSE_URL = re.compile(
    r"creativecommons\.org/(licenses|publicdomain)/([a-z-]+)/(\d\.\d)", re.I
)


def license_from_url(url: str | None) -> str | None:
    """Map a Creative Commons URL to a name in PERMITTED_LICENSES, or None.

    Non-commercial and no-derivatives variants return None on purpose.
    """
    if not url:
        return None
    m = _LICENSE_URL.search(url)
    if not m:
        return None
    family, code, version = m.group(1).lower(), m.group(2).lower(), m.group(3)
    if family == "publicdomain":
        name = {"zero": "CC0 1.0", "mark": "Public Domain"}.get(code)
    else:
        name = f"CC {code.upper()} {version}"
    return name if name in PERMITTED_LICENSES else None


def normalize_text(text: str) -> str:
    """NFC, trimmed lines, single spaces, no blank lines. Line breaks kept."""
    text = unicodedata.normalize("NFC", text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def content_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def slug(value: str) -> str:
    """ASCII, lower-case, dash-separated. Used in ids and file names."""
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = re.sub(r"[^A-Za-z0-9.]+", "-", value).strip("-").lower()
    return value or "x"


FIELD_ORDER = [
    "id",
    "source_id",
    "tradition",
    "work",
    "work_id",
    "author",
    "date",
    "ref",
    "citation",
    "language",
    "kind",
    "text",
    "edition",
    "topics",
    "source_url",
    "retrieved_at",
    "content_hash",
    "license",
    "license_url",
    "license_basis",
    "attribution",
]


@dataclass
class Record:
    id: str
    source_id: str
    tradition: str
    work: str
    work_id: str
    author: str | None
    date: str | None
    ref: str
    citation: str
    language: str
    kind: str  # "original" or "translation"
    text: str
    edition: str | None
    topics: list[str] = field(default_factory=list)
    source_url: str = ""
    retrieved_at: str = ""
    content_hash: str = ""
    license: str = ""
    license_url: str = ""
    license_basis: str = ""
    attribution: str = ""

    def to_json(self) -> str:
        data = asdict(self)
        ordered = {key: data[key] for key in FIELD_ORDER}
        return json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))


def make_id(source_id: str, work_id: str, language: str, ref: str) -> str:
    return f"{source_id}:{work_id}:{language}:{slug(ref)}"


_NUM = re.compile(r"(\d+)")


def natural_key(value: str) -> list:
    """Sort '1.10' after '1.9'. Used for stable ordering inside a file."""
    return [(0, int(p)) if p.isdigit() else (1, p) for p in _NUM.split(value) if p != ""]


_RAW_GITHUB = re.compile(r"^https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)$")


def source_page(source_url: str) -> str:
    """A page a person can open for a source URL. GitHub raw URLs map to the
    file's page on github.com; anything else is its own page."""
    match = _RAW_GITHUB.match(source_url)
    if not match:
        return source_url
    owner, repo, revision, path = match.groups()
    return f"https://github.com/{owner}/{repo}/blob/{revision}/{path}"


def cite_as(record: dict) -> str:
    """One citation string for a passage, built only from the record's own fields.

    The form is fixed, so the same passage always gives the same string:
    reference, edition (when the source file states one), who to credit, the
    pinned URL, when it was retrieved, the licence, and the passage id.
    """
    parts = [record["citation"]]
    if record.get("edition"):
        parts.append(f"Edition: {record['edition']}")
    parts.append(record["attribution"])
    parts.append(f"{record['source_url']} (retrieved {record['retrieved_at']}; {record['license']})")
    parts.append(f"Passage id {record['id']}")
    return ". ".join(part.rstrip(".") for part in parts) + "."
