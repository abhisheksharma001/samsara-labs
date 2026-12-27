"""A plain web page: one passage per paragraph inside a chosen container.

The file entry in the manifest names the container:

    {"url": "https://example.org/text/1", "container": {"tag": "div",
     "attr": "class", "value": "mw-parser-output"}, "blocks": ["p", "li"]}

No JavaScript is run and no links are followed. Websites are only fetched
when robots.txt allows it (see fetch.py).
"""

from __future__ import annotations

from html.parser import HTMLParser

from .base import Adapter, Parsed, Passage, Skip, wanted

VOID = {"br", "img", "hr", "input", "meta", "link", "area", "base", "col", "wbr"}
IGNORED = {"script", "style", "sup", "nav", "footer", "table"}


class _Extractor(HTMLParser):
    def __init__(self, container: dict | None, blocks: set[str]):
        super().__init__(convert_charrefs=True)
        self.container = container
        self.blocks = blocks
        self.depth = 0 if container else 1  # >0 while inside the container
        self.ignore = 0
        self.block_depth = 0
        self.current: list[str] = []
        self.paragraphs: list[str] = []
        self.title: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            if tag == "br" and self.block_depth:
                self.current.append("\n")
            return
        if tag == "title":
            self.in_title = True
        if self.container and self.depth == 0:
            want = self.container
            values = (dict(attrs).get(want.get("attr", "id")) or "").split()
            if tag == want.get("tag", "div") and want.get("value") in values:
                self.depth = 1
            return
        if self.container:
            self.depth += 1
        if tag in IGNORED:
            self.ignore += 1
        elif tag in self.blocks and not self.ignore:
            self.block_depth += 1

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if tag == "title":
            self.in_title = False
        if self.depth == 0:
            return
        if tag in IGNORED and self.ignore:
            self.ignore -= 1
        elif tag in self.blocks and self.block_depth:
            self.block_depth -= 1
            if self.block_depth == 0:
                text = "".join(self.current).strip()
                if text:
                    self.paragraphs.append(text)
                self.current = []
        if self.container:
            self.depth -= 1

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.depth and self.block_depth and not self.ignore:
            self.current.append(data)


class HtmlPageAdapter(Adapter):
    name = "html_page"

    def parse(self, body: bytes, source: dict, work: dict, file: dict) -> Parsed:
        parser = _Extractor(file.get("container"), set(file.get("blocks") or ["p"]))
        parser.feed(body.decode(file.get("encoding", "utf-8"), errors="replace"))
        parser.close()
        prefix = file.get("ref_prefix", "")
        passages = [
            Passage(f"{prefix}{number}", text)
            for number, text in enumerate(parser.paragraphs, 1)
            if wanted(f"{prefix}{number}", work.get("select"))
        ]
        if not passages:
            raise Skip("no paragraphs found in the chosen container")
        return Parsed(passages=passages, extra={"page_title": "".join(parser.title).strip()})
