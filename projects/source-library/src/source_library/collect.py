"""Run the manifest: fetch each listed file, parse it, write JSONL.

    python -m source_library.collect                # everything enabled
    python -m source_library.collect --only dcs     # one source
    python -m source_library.collect --offline      # cache only, no network

Output is deterministic. Passages keep document order, files follow manifest
order, JSON keys have a fixed order, and `retrieved_at` only changes when the
fetched bytes change. Running twice gives an empty `git diff`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .adapters import ADAPTERS, Skip
from .fetch import DEFAULT_MAX_BYTES, USER_AGENT, FetchError, Fetcher
from .records import (
    PERMITTED_LICENSES,
    Record,
    content_hash,
    make_id,
    normalize_text,
)

PROJECT = Path(__file__).resolve().parents[2]
SOURCE_BASIS = "statement by the source; quoted in SOURCES.md"


def load_manifest(path: Path) -> dict:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    seen = set()
    for source in manifest["sources"]:
        if source["id"] in seen:
            raise ValueError(f"duplicate source id {source['id']}")
        seen.add(source["id"])
        if source["adapter"] not in ADAPTERS:
            raise ValueError(f"{source['id']}: unknown adapter {source['adapter']}")
        if source.get("enabled") and not source.get("works"):
            raise ValueError(f"{source['id']}: enabled but lists no works")
        if not source.get("enabled") and not source.get("not_run_reason"):
            raise ValueError(f"{source['id']}: disabled sources must say why")
        limit = source.get("max_bytes", DEFAULT_MAX_BYTES)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            raise ValueError(f"{source['id']}: max_bytes must be a positive whole number")
        for name, url in (source.get("companions") or {}).items():
            if not isinstance(url, str) or not url.startswith("https://"):
                raise ValueError(f"{source['id']}: companion '{name}' needs an https URL")
        for work in source.get("works", []):
            if "date" in work:
                raise ValueError(
                    f"{source['id']}/{work['work_id']}: a date may not be typed into the manifest. "
                    "It is read from the source file's own header, or it stays empty"
                )
    return manifest


def file_url(source: dict, file: dict) -> str:
    return file.get("url") or source["base_url"] + _quote(file["path"])


def _quote(path: str) -> str:
    from urllib.parse import quote

    return quote(path, safe="/")


def _load_log(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    entries = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)
    return {entry["url"]: entry for entry in entries}


def _write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def collect(
    manifest: dict,
    data_dir: Path,
    fetcher: Fetcher,
    *,
    only: set[str] | None = None,
    refresh: bool = False,
    log=lambda message: None,
) -> dict:
    """Returns the report that is also written to data/collection_report.json."""
    log_path = data_dir / "fetch_log.jsonl"
    fetch_log = _load_log(log_path)
    report_path = data_dir / "collection_report.json"
    previous = json.loads(report_path.read_text("utf-8")) if report_path.exists() else {}
    previous_sources = {s["id"]: s for s in previous.get("sources", [])}
    sources_report = []
    ceiling = fetcher.max_bytes

    def fetch(url: str) -> tuple[bytes, str]:
        """Fetch through the cache and keep the log. Returns the bytes and the
        time the bytes with this hash were first fetched."""
        fetched = fetcher.get(url, refresh=refresh)
        logged = fetch_log.get(url)
        retrieved_at = (
            logged["retrieved_at"]
            if logged and logged["sha256"] == fetched.sha256
            else fetched.retrieved_at
        )
        fetch_log[url] = {
            "url": url,
            "sha256": fetched.sha256,
            "bytes": len(fetched.body),
            "retrieved_at": retrieved_at,
        }
        return fetched.body, retrieved_at

    for source in manifest["sources"]:
        entry = {
            "id": source["id"],
            "name": source["name"],
            "status": "collected",
            "records": 0,
            "files": [],
        }
        if not source.get("enabled"):
            entry["status"] = "not run"
            entry["reason"] = source["not_run_reason"]
            sources_report.append(entry)
            continue
        if only and source["id"] not in only:
            sources_report.append(previous_sources.get(source["id"], {**entry, "status": "not run in this pass"}))
            continue

        adapter = ADAPTERS[source["adapter"]]
        source_dir = data_dir / "passages" / source["id"]
        written: set[Path] = set()
        if source.get("min_interval") is not None:
            fetcher.min_interval = source["min_interval"]
        # A source may raise the size cap for its own files; nobody else gets it.
        fetcher.max_bytes = min(ceiling, source.get("max_bytes", DEFAULT_MAX_BYTES))

        for work in source["works"]:
            by_language: dict[str, list[Record]] = {}
            seen_ids: dict[str, int] = {}
            for file in work["files"]:
                url = file_url(source, file)
                file_entry = {"work_id": work["work_id"], "url": url, "language": file["language"]}
                entry["files"].append(file_entry)
                if file.get("enabled") is False:
                    file_entry.update(status="not run", reason=file["not_run_reason"])
                    continue
                # `companions` are files the adapter needs beside the text itself,
                # e.g. a list of titles. They are fetched and logged like any other.
                wanted_urls = [url, *(source.get("companions") or {}).values()]
                bodies = []
                try:
                    for wanted_url in wanted_urls:
                        bodies.append(fetch(wanted_url))
                except FetchError as error:
                    failed_url = wanted_urls[len(bodies)]
                    reason = error.reason if failed_url == url else f"companion file {failed_url}: {error.reason}"
                    file_entry.update(status="failed", reason=reason)
                    log(f"  FAILED  {failed_url}: {error.reason}")
                    continue
                body, retrieved_at = bodies[0]
                extra = {}
                if source.get("companions"):
                    extra["companions"] = {
                        name: fetched[0] for name, fetched in zip(source["companions"], bodies[1:])
                    }
                try:
                    parsed = adapter.parse(body, source, work, file, **extra)
                    license_name = parsed.license or source.get("license")
                    if license_name not in PERMITTED_LICENSES:
                        raise Skip(f"licence '{license_name}' does not permit redistribution here")
                except Skip as skip:
                    file_entry.update(status="skipped", reason=str(skip))
                    log(f"  SKIPPED {url}: {skip}")
                    continue

                title = work.get("work") or parsed.work or work["work_id"]
                author = work.get("author") or parsed.author
                language = file["language"]
                records = by_language.setdefault(language, [])
                count = 0
                for passage in parsed.passages:
                    text = normalize_text(passage.text)
                    if not text:
                        continue
                    record_id = make_id(source["id"], work["work_id"], language, passage.ref)
                    seen_ids[record_id] = seen_ids.get(record_id, 0) + 1
                    if seen_ids[record_id] > 1:
                        record_id = f"{record_id}~{seen_ids[record_id]}"
                    records.append(
                        Record(
                            id=record_id,
                            source_id=source["id"],
                            tradition=work.get("tradition") or source["tradition"],
                            work=title,
                            work_id=work["work_id"],
                            author=author,
                            date=parsed.date,
                            ref=passage.ref,
                            citation=passage.citation
                            or ", ".join(p for p in (author, title, passage.ref) if p),
                            language=language,
                            kind=file["kind"],
                            text=text,
                            edition=file.get("edition") or parsed.edition,
                            topics=sorted(work.get("topics", [])),
                            source_url=url,
                            retrieved_at=retrieved_at,
                            content_hash=content_hash(text),
                            license=license_name,
                            license_url=parsed.license_url
                            or source.get("license_url")
                            or PERMITTED_LICENSES[license_name],
                            license_basis=parsed.license_basis or SOURCE_BASIS,
                            attribution=file.get("attribution") or source["attribution"],
                        )
                    )
                    count += 1
                file_entry.update(status="ok", records=count, title=title)
                if parsed.edition:
                    file_entry["edition"] = parsed.edition
                if parsed.date:
                    file_entry["date"] = parsed.date
                file_entry["license"] = license_name
                entry["records"] += count
                log(f"  ok      {count:6d}  {work['work_id']} [{language}]")

            for language, records in by_language.items():
                path = source_dir / f"{work['work_id']}.{language}.jsonl"
                _write_lines(path, [record.to_json() for record in records])
                written.add(path)

        failed = [f for f in entry["files"] if f.get("status") == "failed"]
        if not failed and source_dir.exists():
            for stale in sorted(source_dir.glob("*.jsonl")):
                if stale not in written:
                    stale.unlink()
        if entry["records"] == 0:
            entry["status"] = "nothing collected"
        sources_report.append(entry)

    fetcher.max_bytes = ceiling
    _write_lines(
        log_path,
        [json.dumps(fetch_log[url], ensure_ascii=False, sort_keys=True) for url in sorted(fetch_log)],
    )
    report = {
        "manifest_version": manifest.get("version"),
        "total_records": sum(s.get("records", 0) for s in sources_report),
        "sources": sources_report,
    }
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    return report


def offline_transport(url: str, headers: dict):
    raise FetchError(url, "offline run and the file is not in the cache")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--manifest", type=Path, default=PROJECT / "manifest.json")
    parser.add_argument("--data", type=Path, default=PROJECT / "data")
    parser.add_argument("--cache", type=Path, default=PROJECT / ".cache" / "fetch")
    parser.add_argument("--only", nargs="*", help="source ids to run")
    parser.add_argument("--refresh", action="store_true", help="ignore the cache")
    parser.add_argument("--offline", action="store_true", help="use the cache only")
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between requests to one host")
    args = parser.parse_args(argv)

    manifest = load_manifest(args.manifest)
    fetcher = Fetcher(
        args.cache,
        min_interval=args.interval,
        # Large enough for the source that asks for most; `collect` lowers it per source.
        max_bytes=max(
            [DEFAULT_MAX_BYTES]
            + [s["max_bytes"] for s in manifest["sources"] if s.get("enabled") and "max_bytes" in s]
        ),
        user_agent=manifest.get("user_agent") or USER_AGENT,
        transport=offline_transport if args.offline else None,
        respect_robots=not args.offline,
    )
    report = collect(
        manifest,
        args.data,
        fetcher,
        only=set(args.only) if args.only else None,
        refresh=args.refresh,
        log=lambda message: print(message, file=sys.stderr),
    )
    from .sources_md import write_sources_md

    write_sources_md(manifest, report, args.manifest.parent / "SOURCES.md")
    for source in report["sources"]:
        print(f"{source['id']:24s} {source['status']:20s} {source.get('records', 0):7d}")
    print(f"{'total':24s} {'':20s} {report['total_records']:7d}")
    print(f"network requests made: {fetcher.requests_made}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
