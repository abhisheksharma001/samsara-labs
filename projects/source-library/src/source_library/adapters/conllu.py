"""CoNLL-U files as published by the Digital Corpus of Sanskrit (DCS).

Only the comment lines are used: the text name, the chapter citation and each
sentence's `# text =`. Lines that share a `sent_counter` are one verse or
sentence, so they become one passage with a line break between them. The
reference is the corpus's own citation form, e.g. "KṛṣiPar, 1, 4".
"""

from __future__ import annotations

from .base import Adapter, Parsed, Passage, Skip, wanted


class ConlluAdapter(Adapter):
    name = "conllu"

    def parse(self, body: bytes, source: dict, work: dict, file: dict) -> Parsed:
        try:
            lines = body.decode("utf-8").splitlines()
        except UnicodeDecodeError as error:
            raise Skip(f"not UTF-8 ({error})") from error

        title = chapter = None
        order: list[str] = []
        groups: dict[str, list[str]] = {}
        text: str | None = None
        counter: str | None = None
        run = 0

        def flush() -> None:
            nonlocal text, counter
            if text is None:
                return
            key = counter if counter is not None else f"line{len(order) + 1}"
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(text)
            text = counter = None

        for line in lines:
            if line.startswith("## text:"):
                title = line.split(":", 1)[1].strip()
            elif line.startswith("## chapter:"):
                chapter = line.split(":", 1)[1].strip()
            elif line.startswith("# text ="):
                flush()
                text = line.split("=", 1)[1].strip()
                run += 1
            elif line.startswith("# sent_counter ="):
                counter = line.split("=", 1)[1].strip()
        flush()

        if not chapter:
            raise Skip("no '## chapter:' line (not a DCS CoNLL-U file)")
        passages = []
        for key in order:
            ref = f"{chapter}, {key}"
            if wanted(ref, work.get("select")):
                passages.append(Passage(ref, "\n".join(groups[key]), citation=f"{ref} (DCS)"))
        if not passages:
            raise Skip("no '# text =' sentences found")
        return Parsed(passages=passages, work=title)
