"""Kanseki Repository (Kanripo) text files in Mandoku format.

    #+TITLE: 九章算術
    #+PROPERTY: JUAN 1
    <pb:KR3f0032_SBCK_001-1a>¶
    九章算術卷第一¶

One passage per page (<pb:...>). The reference is "<juan>-<page>", e.g.
"001-1a". Commentary printed in half-size characters stays inline in
parentheses, as in the source.
"""

from __future__ import annotations

import re

from .base import Adapter, Parsed, Passage, Skip, wanted

_PB = re.compile(r"<pb:[^_>]+_[^_>]+_([^>]+)>")
_MARK = re.compile(r"<[^>]*>")


class KanripoAdapter(Adapter):
    name = "kanripo"

    def parse(self, body: bytes, source: dict, work: dict, file: dict) -> Parsed:
        try:
            lines = body.decode("utf-8").splitlines()
        except UnicodeDecodeError as error:
            raise Skip(f"not UTF-8 ({error})") from error

        title = edition = None
        passages: list[Passage] = []
        ref: str | None = None
        buffer: list[str] = []

        def flush() -> None:
            if ref and buffer and wanted(ref, work.get("select")):
                passages.append(Passage(ref, "\n".join(buffer)))
            buffer.clear()

        for line in lines:
            if line.startswith("#+TITLE:"):
                title = line.split(":", 1)[1].strip()
            elif line.startswith("#+PROPERTY: BASEEDITION"):
                edition = line.split("BASEEDITION", 1)[1].strip()
            if line.startswith("#"):
                continue
            page = _PB.search(line)
            if page:
                flush()
                ref = page.group(1)
            cleaned = _MARK.sub("", line).replace("¶", "").strip(" \u3000\t")
            if cleaned:
                buffer.append(cleaned)
        flush()

        if not passages:
            raise Skip("no <pb:...> pages found (not a Mandoku text file)")
        return Parsed(
            passages=passages,
            work=title,
            edition=f"Kanripo base edition {edition}" if edition else None,
        )
