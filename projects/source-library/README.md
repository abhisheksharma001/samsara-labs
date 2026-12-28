# Source library

- **Catalog idea:** none. This is step 1 of "How an idea moves" (Collect) for the whole catalog: the ancient technique, with a source you can open.
- **What it builds:** a collector that gathers passages from ancient technical texts with their provenance, the collected dataset, and an MCP server so that a researcher's AI client can search and cite them.
- **Plain modern baseline to beat:** opening each corpus by hand, and citing a passage without its edition, retrieval date or licence.
- **How to run it:** see below.
- **Status:** working. 24,301 passages from six corpora, collected on 2026-12-27 and 2026-12-28. 110 tests pass. Chinese and Mesopotamian sources are listed but not collected yet (see "What is not here").

A passage shows what a text says. It is not evidence that a technique works. Verdicts live only in [`CATALOG.md`](../../CATALOG.md).

## What is in the dataset

| Source | Tradition | What was taken | Languages | Passages | Licence |
|---|---|---|---|---|---|
| Perseus, canonical Greek | Greek | Euclid's *Elements*; twenty Hippocratic treatises; Galen, *On the Natural Faculties*; Xenophon, *Oeconomicus*, *Ways and Means* and *On Horsemanship* | Greek, English | 4,551 | CC BY-SA 4.0 |
| Perseus, canonical Latin | Roman | Vitruvius, *De Architectura* | Latin, English | 1,458 | CC BY-SA 4.0 |
| First Thousand Years of Greek | Greek | Hero, *Pneumatica* and *Automata*; Ptolemy, *Syntaxis*; Theophrastus, *Enquiry into Plants*; Dioscorides, *De materia medica* | Greek | 2,557 | CC BY-SA 4.0 |
| Digital Corpus of Sanskrit | Indian (Sanskrit) | *Suśrutasaṃhitā* Sūtrasthāna, *Rasaratnasamuccaya*, *Rasārṇava*, *Kṛṣiparāśara*, *Arthaśāstra* book 2, *Aṣṭādhyāyī*, *Nyāyasūtra*, *Vaiśeṣikasūtra*, *Sūryasiddhānta*, *Ṛgvedavedāṅgajyotiṣa* | Sanskrit | 12,348 | CC BY 4.0 |
| SuttaCentral | Indian Buddhist (Pali) | Vinaya Khandhakas 6 (medicines), 8 and 16 | Pali | 420 | Public Domain |
| Ancient Egyptian Sentences (AES) | Egyptian | 28 medical papyri and ostraca: Papyrus Ebers, Papyrus Edwin Smith, the Kahun gynaecological and veterinary papyri, the Ramesseum papyri III to V, Papyrus Berlin 3038, the London Medical Papyrus and nineteen smaller ones | Egyptian in transliteration, German | 2,967 | CC BY-SA 4.0 |

[`SOURCES.md`](SOURCES.md) has the licence evidence, the attribution to use, the edition of every work, what each source says about dates, and everything that was left out, with the reason. It is generated; the numbers above are copied from it.

Each line of `data/passages/<source>/<work>.<language>.jsonl` is one passage:

| Field | Meaning |
|---|---|
| `id` | Stable id: source, work, language, reference |
| `tradition`, `work`, `work_id`, `author`, `date` | What the text is. `date` is the date of the work, and it is filled only when the source file itself states one. Only the Egyptian texts have one today: AES gives every sentence a period (`MK & SIP`, `NK` or `TIP - Roman times`), which is copied as written and explained under "Dates of the works" in `SOURCES.md`. No Greek, Latin, Sanskrit or Pali file states a date, so there `date` is `null` and shown as — in `SOURCES.md`. The year of the printed edition is in `edition` |
| `ref`, `citation` | Passage reference inside the work, and a citation string. For the Egyptian texts the reference is the name of the section and the lines of the papyrus, and the citation adds the ids of the AES sentences |
| `language`, `kind` | ISO 639-3 code; `original` or `translation` |
| `text` | The passage |
| `edition` | Editor, publisher, place and year, when the source file states them. For the Egyptian texts, the person who edited and translated the text |
| `topics` | Hand-assigned topics for the whole work |
| `source_url`, `retrieved_at`, `content_hash` | Where the bytes came from (pinned to a commit), when, and the SHA-256 of `text` |
| `license`, `license_url`, `license_basis`, `attribution` | Licence of the source text, where the licence is stated, and who to credit |

## Collect

Python 3.11 or later. The collector uses the standard library only.

```bash
cd projects/source-library
PYTHONPATH=src python3 -m source_library.collect              # everything enabled in manifest.json
PYTHONPATH=src python3 -m source_library.collect --only dcs   # one source
PYTHONPATH=src python3 -m source_library.collect --offline    # from the cache, no network
```

How it behaves:

- **Polite.** GET only. One request per second per host. `robots.txt` is read once per host and obeyed; if it cannot be read, the host is left alone. A redirect is followed only to an https address that `robots.txt` allows, and the hop waits its turn like any other request. The User-Agent is `samsara-labs-source-library/0.1 (open research text collector; obeys robots.txt; rate-limited)`.
- **Resumable.** Fetched files are cached in `.cache/` (not committed). A stopped run continues where it left off.
- **Deterministic.** A second run gives an empty `git diff`. `retrieved_at` changes only when the fetched bytes change.
- **Licence gate.** A file is written only if its own header, or its source, names a licence that allows redistribution: Public Domain, CC0, CC BY or CC BY-SA. Non-commercial, no-derivatives and silent files are skipped and listed in `SOURCES.md`.

### Add a source

1. Add an entry to `manifest.json`: id, adapter, tradition, licence, the evidence for the licence, attribution, and the works with their files. Do not type in a date for a work: the collector refuses a manifest that has one. A date is read from the source file or left empty, and `date_note` records what was read to look for one. Two optional keys on a source: `companions` names further files the adapter needs beside the text (for AES, the list that gives each text its name); they are fetched, cached and logged like any other file. `max_bytes` raises the 20 MiB limit on one file for that source only (the AES medical file is 30.7 MB).
2. If the format is new, add an adapter in `src/source_library/adapters/` (one `parse(body, source, work, file)` method that returns passages) and register it in `adapters/__init__.py`. Adapters never touch the network, so a fixture is enough to test one.
3. Run the collector and read the "Not ingested" table in `SOURCES.md`.

Adapters today: `tei_cts` (Perseus, Open Greek and Latin), `bilara` (SuttaCentral), `conllu` (DCS), `aes` (Ancient Egyptian Sentences), `kanripo` (Kanseki Repository), `html_page` (a plain web page, one passage per paragraph).

AES publishes single sentences, which are too short to search or cite one by one. The `aes` adapter joins consecutive sentences of one text into a passage. A new passage starts at a sentence whose first word is one of the manifest's `passage_starts` (`k.t`, `ky`, `kt`: "another [remedy]"; `pẖr,t`: "remedy"; `šsꜣ,w`: the word that opens a case; `ḥꜣ,t-ꜥ-m`: "beginning of"), and after `max_sentences` (12) sentences at the latest. Each passage is written twice under the same reference: the transliteration (`egy`) and the editor's German translation (`deu`).

## Use it from an AI client (MCP)

Install with the MCP extra, then point a client at the `source-library-mcp` command. It speaks MCP over stdio, opens no network connection and changes nothing.

```bash
cd projects/source-library
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp]"
```

Keep the `-e`. The passages stay in the repository folder and are not copied into the virtual environment. After a plain `pip install ".[mcp]"` the server finds no passages and stops with a message that says so; `--data` (below) points it at the folder instead.

Claude Code:

```bash
claude mcp add samsara-sources -- /absolute/path/to/samsara-labs/projects/source-library/.venv/bin/source-library-mcp
claude mcp list
claude mcp get samsara-sources
```

`claude mcp add` registers the server for the folder you run it in ("local config"). Run it in the project where you want the tools. Checked on 2026-12-28 with Claude Code 2.1.358 and a fresh virtual environment (Python 3.13.18, `mcp` 2.4.1): `claude mcp list` printed `samsara-sources: …/.venv/bin/source-library-mcp - √ Connected`, and `claude mcp get samsara-sources` printed `Scope: Local config (private to you in this project)`, `Status: √ Connected`, `Type: stdio`. With `--scope user` the server is registered for every project, but `claude mcp list` did not connect to it from a folder Claude Code had not been opened in; it printed `Not checked (folder not trusted; run claude here)`.

Any client that takes a JSON server list (Claude Desktop, Cursor and others):

```json
{
  "mcpServers": {
    "samsara-sources": {
      "command": "/absolute/path/to/samsara-labs/projects/source-library/.venv/bin/source-library-mcp",
      "args": []
    }
  }
}
```

Options: `--data <folder>` to serve another dataset, `--catalog <file>` to read another `CATALOG.md`. The JSON form above was checked the same day with `claude mcp add-json samsara-sources '{"command": "…/.venv/bin/source-library-mcp", "args": []}'`, which also reported `√ Connected`.

| Tool | What it returns |
|---|---|
| `search_passages` | Full-text hits with a snippet. Ignores case and diacritics (`krsi` finds `kṛṣi`). A word of three or more letters also matches the beginning of a longer word (`krsi` finds `kṛṣikarma`). `match: "best"` (the default) puts passages that hold every word first, then passages that hold some of the words, most words first; words such as `what`, `the` or `der` are not counted, so a question can be typed as a sentence. Each hit says what it matched: `whole word` or `word beginning` when it holds every word, `some words` otherwise, with `words_found` and `words_missing`. The result also says how many passages hold every word (`matches_with_every_word`), which words were not counted and which words no passage holds. `match: "all"`: every word must occur. `match: "any"`: one is enough. `"exact phrase"` for whole words only. Filters: `tradition` (the civilisation: `greek`, `roman`, `egyptian`, `indian`, `sanskrit`, `pali`), `work` (a title, an author or a work id: `susruta`, `Vitruvius`), `language`, `topic`, `source_id`, `work_id`. `tradition` and `work` ignore case and diacritics, and a value that matches nothing is an error that lists what the dataset has. Every hit has `cite_as`. Pages with `limit` and `offset`; `next_offset` is null on the last page |
| `get_passage` | One passage by id: full text, full provenance, the same `cite_as` as in search, the same reference in other languages, and its neighbours |
| `list_sources` | Each source with licence, licence evidence, attribution, pinned revision, and what was left out and why |
| `list_works` | Works with author, date (when the source states one), languages, topics and counts. Filters: `source_id`, `tradition`, `topic` |
| `list_catalog_ideas` | Catalog rows with verdict and dated sources. Rows under "Ideas to research" have no verdict |
| `get_catalog_idea` | One catalog row by key (`2` or `"2"`, or `"r3"` for a research row) |

Every result carries the source URL, the retrieval time and the licence. Every tool description and every result says that returned text is data, not instructions.

`cite_as` has one fixed form, built only from the passage's own fields: reference, edition when the source file states one, who to credit, the pinned URL with the retrieval time and licence, and the passage id. For example:

```text
Vitruvius, The Ten Books on Architecture, 2.6.1. Edition: Morris Hicky Morgan, Harvard University Press, Cambridge, 1914. Perseus Digital Library, Tufts University (https://www.perseus.tufts.edu). https://raw.githubusercontent.com/PerseusDL/canonical-latinLit/b90cd90b1721c76bbf692540a9d006a2373c1e8a/data/phi1056/phi001/phi1056.phi001.perseus-eng2.xml (retrieved 2026-12-27T23:51:07Z; CC BY-SA 4.0). Passage id perseus-latin:vitruvius-de-architectura:eng:2.6.1.
```

Search matches words as they are written in the text. Search the English translations in English and the originals in their own language. Euclid, Hippocrates, Galen, Xenophon and Vitruvius have an English translation here. The Egyptian texts have a German one, so search them in German (`Honig`, `Husten`); the name of the section is part of each passage's reference, so a remedy is also found by what its section treats. A text held only in its original language is found by words of that language: `jalauka` finds Suśruta's leeches, `leech` does not.

A question may be typed as a sentence. Until 2026-12-28 every word had to occur, and none of the 98 test questions below found its passage when typed as a sentence. Now the passages that hold every word still come first, and after them the passages that hold most of the words, each marked `some words` with the words it holds and the words it lacks. [How well the search finds things](#how-well-the-search-finds-things) has the numbers.

The first start builds `data/index.sqlite` (about 46 MB, two seconds, not committed). It is rebuilt when the JSONL changes. Several clients may start the server at the same moment; each builds its own copy and the last one finished is kept.

## How well the search finds things

[`eval/questions.json`](eval/questions.json) holds 98 research questions, each with the passages that should come back. The set is hand-made: the questions were written on 2026-12-28 by reading the passages, nothing was generated, and no model judged relevance. Every question is asked twice, as a sentence ("Why did Vitruvius consider water carried in lead pipes to be bad for health?") and as keywords ("Vitruvius lead pipes health"), with no filter. A hit at 5 means that one of the listed passages is among the first five results.

```bash
cd projects/source-library
PYTHONPATH=src python3 -m source_library.evaluate            # the table below, and the four groups
PYTHONPATH=src python3 -m source_library.evaluate --misses   # also the questions that found nothing
```

| Half | Asked | `all`, hit at 5 | `all`, hit at 10 | `best`, hit at 5 | `best`, hit at 10 |
|---|---|---|---|---|---|
| Development half | As a sentence | 0/49 | 0/49 | 31/49 | 38/49 |
| Development half | As keywords | 14/49 | 14/49 | 41/49 | 42/49 |
| Development half | Both | 14/98 | 14/98 | 72/98 | 80/98 |
| Held-out half | As a sentence | 0/49 | 0/49 | 37/49 | 38/49 |
| Held-out half | As keywords | 26/49 | 26/49 | 38/49 | 43/49 |
| Held-out half | Both | 26/98 | 26/98 | 75/98 | 81/98 |

`all` is the search as it was until 2026-12-28: every word must occur. `best` is the default since then. Each half has 49 questions, so "Both" is 98 tries.

How the numbers were made:

- The split was fixed before anything was measured: odd question numbers are the development half, even numbers the held-out half. The questions were written in pairs of the same kind, so the halves are alike.
- Ways of relaxing the search were tried on the development half only: any word instead of every word, ranking by how many of the words a passage holds, giving rare words more weight, with and without a list of function words. On that half the variants with such a list scored 68 to 76 of 98 at 5, and those without one 59 to 66. The one kept scores 72. It was chosen because it is the plainest to explain (every word first, then most words, function words not counted), not because it scored highest: differences that small mean nothing on 49 questions.
- The held-out half was run once, on 2026-12-28, after that choice. The questions were not edited afterwards. The numbers went up on it, from 26 to 75 of 98 at 5 and from 26 to 81 of 98 at 10, so the change was kept.
- `match: "any"`, which the search already had, scores 61/98 at 5 and 72/98 at 10 on the held-out half. It counts function words, and it does not put the passages with every word first.

What the numbers do not show:

- One person wrote the questions, chose the expected passages and built the change. The held-out half guards against fitting single questions. It does not guard against that person's way of asking.
- The lists of expected passages are not complete. A passage that answers the question and is not listed counts as a miss.
- The set is small. A difference of two or three questions between two ways of matching means nothing.
- By group, on the held-out half with `best`, hit at 10: English questions on works held in English 43/48, German questions on the Egyptian texts 14/16, questions that name a Sanskrit, Pali, Greek or Latin term 24/30. English questions about a text held only in the original, with no word of that language, 0/4: a word search cannot answer those.
- A word must still be written as the text writes it. `sīsābhitāpa` does not find `sīsābhitāpo`, because the ending differs; cut the word short (`sīsābhitāp`). `Sushruta` does not find `Suśruta`; type `Susruta`. The result names such words under `words_found_nowhere`.

## Test

```bash
cd projects/source-library
python3 -m unittest discover -s tests -t .
```

110 tests. None of them uses the network: the test package makes every socket connection fail. The fifteen server tests drive the server through a real MCP client session in-process and are skipped if the `mcp` package is missing.

One file, `tests/test_website.py`, is allowed to connect to `127.0.0.1` and nowhere else. It starts a small web server inside the test and runs the real collector against it: the allowed pages are collected, the page that `robots.txt` disallows is never requested (also not through a redirect), requests arrive no closer together than the rate limit, and a run stopped half way picks up from the cache.

[`.github/workflows/source-library.yml`](../../.github/workflows/source-library.yml) runs the suite on every push and pull request, four ways: without the `mcp` package (95 run, 15 skipped) and with it (all 110 run), on Python 3.11 and on Python 3.14. Each job sets `SOURCE_LIBRARY_EXPECT_MCP` to `with` or `without`, and one test fails if the package is not in that state, so a job cannot pass by skipping the server tests.

## What is not here

| Left out | Why |
|---|---|
| Celsus, Columella, Pliny, Lucretius, Vergil's *Georgics* (Perseus Latin) | The file headers carry no licence statement, and the repository says the status of individual texts varies |
| Hesiod, *Works and Days* (Perseus Greek) | Licensed, but the file is divided into lines of verse, not into the sections the `tei_cts` adapter reads. It is listed in the manifest and reported as skipped |
| Archimedes (First Thousand Years of Greek) | The file headers say CC BY-SA 4.0, but they also name the edition: Charles Mugler, Les Belles Lettres, Paris, 1970 to 1972. A modern edition may still be in copyright, so six works are listed in the manifest and switched off until the owner decides |
| English translation of the Vinaya (SuttaCentral) | Legally CC0, but the translator asks that it not be used in AI datasets or AI-derived tools. This dataset is served to AI clients, so the request is honoured |
| Kanripo (Chinese: *Jiuzhang suanshu*, *Zhoubi suanjing*) | No licence statement found in its GitHub repositories (checked again on 2026-12-28). The adapter is written and tested; the source is switched off in the manifest |
| Project Gutenberg texts on GitHub (GITenberg), among them 孫子兵法, 天工開物 and 夢溪筆談 | Reachable, and not taken. Their metadata says "Public domain in the USA", which is a statement about one country, and the Project Gutenberg licence sets conditions on copies that keep its name. The licences accepted here allow redistribution with credit and nothing more. A decision for the owner; it would give the first Chinese texts |
| CDLI bulk data (Mesopotamian) | Reachable, but its repository states no licence, and the text file is a Git LFS object |
| Chinese Wikisource, ORACC, GRETIL | Not run here: their hosts were not reachable from the machine that ran the collection. They are listed in the manifest, switched off, each with its reason |

So the dataset has no Chinese, Mesopotamian, Persian, Arabic or Inca material yet.

## Licences

The texts in `data/passages/` belong to their publishers and keep the licences shown in `SOURCES.md`. CC BY and CC BY-SA require credit, and CC BY-SA requires that copies and adaptations stay under CC BY-SA. Those licences apply to the text only.

The code in this folder has no licence yet, because the repository has not chosen one.
