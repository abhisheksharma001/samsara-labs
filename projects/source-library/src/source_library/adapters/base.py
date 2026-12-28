"""What an adapter is.

An adapter turns the bytes of one fetched file into passages. It never opens a
connection: the collector fetches, the adapter parses. That keeps adapters
testable from fixtures alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class Skip(Exception):
    """This file must not be ingested. The reason is reported, not hidden."""


@dataclass
class Passage:
    ref: str  # passage or section reference inside the work
    text: str
    citation: str | None = None  # set when the source has its own citation form


@dataclass
class Parsed:
    passages: list[Passage]
    # Facts read from the file itself. They override the manifest.
    work: str | None = None
    author: str | None = None
    edition: str | None = None
    # When the work was composed, only if the file itself says so. Never typed in.
    date: str | None = None
    language: str | None = None
    license: str | None = None
    license_url: str | None = None
    license_basis: str | None = None
    extra: dict = field(default_factory=dict)


class Adapter:
    name = ""

    def parse(self, body: bytes, source: dict, work: dict, file: dict) -> Parsed:
        raise NotImplementedError


def wanted(ref: str, select: dict | None) -> bool:
    """`select.ref_prefixes` keeps a work selective, e.g. ["33.", "34."]."""
    if not select or not select.get("ref_prefixes"):
        return True
    return any(ref == p.rstrip(".") or ref.startswith(p) for p in select["ref_prefixes"])
