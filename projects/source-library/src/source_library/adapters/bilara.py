"""SuttaCentral bilara-data: one JSON object per text, segment id -> string.

Segments are sentences ("pli-tv-kd6:1.1.2"). They are grouped into one passage
per paragraph ("pli-tv-kd6:1.1") by dropping the last number.
"""

from __future__ import annotations

import json

from .base import Adapter, Parsed, Passage, Skip, wanted


class BilaraAdapter(Adapter):
    name = "bilara"

    def parse(self, body: bytes, source: dict, work: dict, file: dict) -> Parsed:
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as error:
            raise Skip(f"not parseable as JSON ({error})") from error
        if not isinstance(data, dict):
            raise Skip("expected a JSON object of segments")

        groups: dict[str, list[str]] = {}
        for segment_id, value in data.items():
            if not isinstance(value, str) or not value.strip():
                continue
            uid, _, numbers = segment_id.partition(":")
            head = numbers.rsplit(".", 1)[0] if "." in numbers else numbers
            groups.setdefault(f"{uid}:{head}", []).append(value.strip())

        passages = [
            Passage(ref, " ".join(parts))
            for ref, parts in groups.items()
            if wanted(ref, work.get("select"))
        ]
        if not passages:
            raise Skip("no segments found")
        return Parsed(passages=passages)
