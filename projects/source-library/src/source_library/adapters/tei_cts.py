"""TEI/EpiDoc files laid out for CTS, as published by the Perseus Digital
Library and Open Greek and Latin: nested <div type="textpart" n="...">.

One passage per innermost textpart. The reference is the chain of `n` values,
e.g. "8.6.10" for book 8, chapter 6, section 10.

Licence gate: the file's own header must name a licence this project may
redistribute. A file whose header is silent is skipped, even when the
repository has a general licence, because these repositories say that the
status of individual texts varies.
"""

from __future__ import annotations

import html.entities
import re
import xml.etree.ElementTree as ET

from ..records import license_from_url
from .base import Adapter, Parsed, Passage, Skip, wanted

TEI = "{http://www.tei-c.org/ns/1.0}"
DROP = {"note", "figure", "pb", "lb", "milestone", "gap", "del", "bibl"}
BLOCK = {"p", "l", "head", "div", "item", "row", "label", "quote"}
_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}


def _fix_entities(data: str) -> str:
    """Older files use HTML entities such as &mdash; without declaring them."""

    def replace(match: re.Match) -> str:
        name = match.group(1)
        if name in _XML_ENTITIES:
            return match.group(0)
        char = html.entities.html5.get(name + ";")
        return char if char else " "

    return _ENTITY.sub(replace, data)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(element: ET.Element) -> str:
    """Text of an element, without notes and page furniture."""
    out: list[str] = []

    def walk(node: ET.Element, top: bool) -> None:
        name = _local(node.tag)
        if not top and name in DROP:
            if node.tail:
                out.append(node.tail)
            return
        if node.text:
            out.append(node.text)
        for child in node:
            walk(child, False)
        if name in BLOCK:
            out.append("\n")
        if not top and node.tail:
            out.append(node.tail)

    walk(element, True)
    return "".join(out)


def _one(header: ET.Element, path: str, ns: str) -> str | None:
    found = header.find(path.replace("t:", ns))
    if found is None:
        return None
    value = " ".join("".join(found.itertext()).split())
    return value or None


class TeiCtsAdapter(Adapter):
    name = "tei_cts"

    def parse(self, body: bytes, source: dict, work: dict, file: dict) -> Parsed:
        try:
            root = ET.fromstring(_fix_entities(body.decode("utf-8")))
        except (ET.ParseError, UnicodeDecodeError) as error:
            raise Skip(f"not parseable as XML ({error})") from error
        ns = TEI if root.tag.startswith(TEI) else ""
        header = root.find(f"{ns}teiHeader")
        text_body = root.find(f".//{ns}body")
        if header is None or text_body is None:
            raise Skip("no TEI header or body")

        licence = header.find(f".//{ns}availability//{ns}licence")
        target = licence.get("target") if licence is not None else None
        name = license_from_url(target)
        if name is None:
            stated = _one(header, ".//t:availability", ns)
            raise Skip(
                "licence in file header is not one we may redistribute: "
                + (f"'{stated[:120]}'" if stated else "no licence statement in the header")
            )

        passages: list[Passage] = []

        def walk(div: ET.Element, chain: list[str]) -> None:
            children = [
                c for c in div if _local(c.tag) == "div" and c.get("type") == "textpart"
            ]
            if not children:
                if chain:
                    ref = ".".join(chain)
                    text = _text(div)
                    if text.strip() and wanted(ref, work.get("select")):
                        passages.append(Passage(ref, text))
                return
            for index, child in enumerate(children, 1):
                walk(child, chain + [child.get("n") or str(index)])

        for top in text_body:
            if _local(top.tag) == "div":
                walk(top, [])
        if not passages:
            raise Skip("no <div type='textpart'> passages found (unsupported layout)")

        editor = _one(header, ".//t:sourceDesc//t:editor", ns) or _one(
            header, ".//t:titleStmt/t:editor", ns
        )
        parts = [
            editor,
            _one(header, ".//t:sourceDesc//t:imprint/t:publisher", ns),
            _one(header, ".//t:sourceDesc//t:imprint/t:pubPlace", ns),
            _one(header, ".//t:sourceDesc//t:imprint/t:date", ns),
        ]
        return Parsed(
            passages=passages,
            work=_one(header, ".//t:titleStmt/t:title", ns),
            author=_one(header, ".//t:titleStmt/t:author", ns),
            edition=", ".join(p for p in parts if p) or None,
            date=_one(header, ".//t:profileDesc/t:creation/t:date", ns),
            license=name,
            license_url=target,
            license_basis="licence element in the file's TEI header",
        )
