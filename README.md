# Saṃsāra Labs

Old ideas, built and tested with today's technology. Any civilisation: Indian, Chinese, Greek, Persian, Roman, Inca and others.

One repository, many projects. The folder is spelled `samsara-labs` so that tools do not trip on the accent marks.

## How an idea moves

An idea passes each step in order.

1. **Collect:** the ancient technique, with a source you can open.
2. **Pair:** the modern technology it could join.
3. **Baseline:** the plain modern way of doing the same job.
4. **Test:** the smallest experiment that could show the ancient version loses.
5. **Verdict:** `supported`, `failed`, `disputed`, `untested` or `not a claim`.
6. **Build:** an idea worth building gets its own folder in `projects/`.

## Rules

- Every claim carries a source link and the date it was read.
- A verdict is on a claim, never on a text or a tradition.
- "This sounds like modern X" is an analogy, not evidence.
- Failed ideas stay in the catalog. They stop the same idea being chased twice.

## Layout

| Path | What it holds |
|---|---|
| [`CATALOG.md`](CATALOG.md) | One row per idea. Start here. |
| [`ideas/_TEMPLATE.md`](ideas/_TEMPLATE.md) | Copy this when an idea gets real work. |
| [`projects/`](projects/) | One folder per project. |
| [`projects/source-library/`](projects/source-library/) | Passages from ancient technical texts with source, date and licence, the collector that gathers them, and an MCP server to search and cite them. |

## Status

Early. The catalog has its first entries.

One project exists: the [source library](projects/source-library/). On 2026-12-27 and 2026-12-28 it collected 24,301 passages from six open corpora: Greek, Latin, Sanskrit, Pali and Egyptian texts on medicine, mathematics, architecture, hydraulics, agriculture, metallurgy, astronomy, grammar and logic. It has no Chinese, Mesopotamian, Persian or Inca material yet. An MCP server lets an AI client search the passages and the catalog and cite each result.

A passage in the library shows what a text says. It is not a verdict.

## Name and license

Not affiliated with any company that uses the name Samsara.

No license has been chosen yet for this repository's own work: the catalog, the documents and the code.

The texts in `projects/source-library/data/passages/` are different. They come from other publishers and keep their own licences (Public Domain, CC BY 4.0, CC BY-SA 4.0), listed with the required credit in [`projects/source-library/SOURCES.md`](projects/source-library/SOURCES.md). CC BY-SA text must stay under CC BY-SA when it is copied or adapted, whatever license this repository later chooses for its code.
