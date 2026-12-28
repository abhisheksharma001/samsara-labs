"""Subcorpus files of AES, the corpus "Ancient Egyptian Sentences".

One file holds every sentence of a subcorpus as a JSON object:

    {"<sentence id>": {"text": "<text id>", "owner": "<editor>", "date": "...",
                       "sentence_translation": "...",
                       "token": [{"written_form": "...", "lineCount": "[53,1]"}]}}

The file names texts by id only. Their names are in a second file, the
concordance of the companion repository AED-TEI, one line per text:

    <subcorpus>:<object>//<text name><TAB><text id>

The collector fetches that file as the companion `names` and hands it in. A
work in the manifest is one object, for example a papyrus: `select.object` is
its name in the concordance, and `select.corpus` the subcorpus.

Sentences are short, so a passage is a run of consecutive sentences of one
text. A new passage starts at a sentence whose first word is one of the
source's `passage_starts` (the words that open a new remedy or case), and
after `max_sentences` sentences at the latest. Both are set in the manifest,
so the rule can be read there. The file's `layer` picks what is written:
`transliteration` (the word forms) or `translation` (the editor's German).
"""

from __future__ import annotations

import hashlib
import html
import json

from ..records import natural_key
from .base import Adapter, Parsed, Passage, Skip

LAYERS = ("transliteration", "translation")
NO_DATE = {"", "unknown"}


def _line(value: str) -> str:
    return value.replace("[", "").replace("]", "").strip()


def _lines(sentence: dict) -> list[str]:
    return [_line(t["lineCount"]) for t in sentence.get("token", []) if t.get("lineCount")]


class AesAdapter(Adapter):
    name = "aes"

    def __init__(self) -> None:
        self._last: tuple[bytes, dict] | None = None  # the same file serves every work

    def _sentences(self, body: bytes) -> dict:
        digest = hashlib.sha256(body).digest()
        if self._last and self._last[0] == digest:
            return self._last[1]
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise Skip(f"not JSON ({error})") from error
        if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
            raise Skip("not an AES sentence file (expected an object of sentences)")
        self._last = (digest, data)
        return data

    @staticmethod
    def _names(companion: bytes, corpus: str, wanted_object: str) -> dict[str, str]:
        """Text id -> text name, for the texts of one object."""
        try:
            lines = companion.decode("utf-8").splitlines()
        except UnicodeDecodeError as error:
            raise Skip(f"concordance is not UTF-8 ({error})") from error
        prefix = f"{corpus}:{wanted_object}//"
        names = {}
        for line in lines:
            name, tab, text_id = line.rpartition("\t")
            name = html.unescape(name)
            if tab and name.startswith(prefix):
                names[text_id.strip()] = name[len(prefix):].strip()
        return names

    def parse(
        self, body: bytes, source: dict, work: dict, file: dict, companions: dict | None = None
    ) -> Parsed:
        layer = file.get("layer")
        if layer not in LAYERS:
            raise Skip(f"file entry needs \"layer\": one of {', '.join(LAYERS)}")
        select = work.get("select") or {}
        if not select.get("object") or not select.get("corpus"):
            raise Skip("work entry needs select.corpus and select.object")
        if not companions or "names" not in companions:
            raise Skip("the concordance (companion 'names') was not provided")
        names = self._names(companions["names"], select["corpus"], select["object"])
        if not names:
            raise Skip(f"the concordance has no text of '{select['corpus']}:{select['object']}'")

        by_text: dict[str, list[tuple[str, dict]]] = {}
        for sentence_id, sentence in self._sentences(body).items():
            if sentence.get("text") in names:
                by_text.setdefault(sentence["text"], []).append((sentence_id, sentence))
        if not by_text:
            raise Skip(f"no sentence of '{select['object']}' in this file")

        starts = set(source.get("passage_starts") or [])
        limit = int(source.get("max_sentences") or 12)
        passages: list[Passage] = []
        seen: dict[str, int] = {}
        dates: set[str] = set()
        owners: list[str] = []
        for text_id in sorted(by_text, key=lambda t: (natural_key(names[t]), t)):
            title = names[text_id]
            if title.strip("〈〉 ") == select["object"]:
                title = ""  # a one-text object: the name adds nothing
            groups: list[list[tuple[str, dict]]] = []
            for sentence_id, sentence in by_text[text_id]:
                dates.add(str(sentence.get("date") or ""))
                if sentence.get("owner") and sentence["owner"] not in owners:
                    owners.append(sentence["owner"])
                tokens = sentence.get("token") or []
                first_word = tokens[0].get("written_form") if tokens else None
                if not groups or first_word in starts or len(groups[-1]) >= limit:
                    groups.append([])
                groups[-1].append((sentence_id, sentence))
            for group in groups:
                lines = [line for _, sentence in group for line in _lines(sentence)]
                span = ""
                if lines:
                    span = lines[0] if lines[0] == lines[-1] else f"{lines[0]}-{lines[-1]}"
                ref = ", ".join(p for p in (title, f"lines {span}" if span else "") if p) or text_id
                seen[ref] = seen.get(ref, 0) + 1
                if seen[ref] > 1:
                    ref = f"{ref} ({seen[ref]})"
                if layer == "translation":
                    parts = [str(s.get("sentence_translation") or "").strip() for _, s in group]
                else:
                    parts = [
                        " ".join(t.get("written_form") or "" for t in s.get("token") or []).strip()
                        for _, s in group
                    ]
                ids = group[0][0] if len(group) == 1 else f"{group[0][0]} to {group[-1][0]}"
                passages.append(
                    Passage(
                        ref,
                        "\n".join(p for p in parts if p),
                        citation=f"{select['object']}, {ref} (AES sentence {ids})",
                    )
                )

        stated = dates - NO_DATE
        return Parsed(
            passages=passages,
            work=select["object"],
            edition=f"Edited and translated by {', '.join(owners)} (the `owner` field of the file)"
            if owners
            else None,
            # One period for the whole object, or nothing: a mixed object gets no date.
            date=stated.pop() if len(stated) == 1 and not (dates & NO_DATE) else None,
        )
