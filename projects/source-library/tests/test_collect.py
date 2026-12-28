import json
import tempfile
import unittest
from pathlib import Path

from source_library.collect import collect, load_manifest, offline_transport
from source_library.fetch import Fetcher
from source_library.records import FIELD_ORDER, content_hash
from source_library.sources_md import write_sources_md

from . import FIXTURES
from .test_fetch import FakeWeb

PAGES = {
    "https://example.org/tei/raw/licensed.xml": "tei_licensed.xml",
    "https://example.org/tei/raw/no-licence.xml": "tei_no_licence.xml",
    "https://example.org/tei/raw/noncommercial.xml": "tei_noncommercial.xml",
    "https://example.org/dcs/K%E1%B9%9B%E1%B9%A3i%20par%2C%201.conllu": "dcs_sample.conllu",
    "https://example.org/b/kd6.json": "bilara_root.json",
}


def web():
    return FakeWeb({url: (FIXTURES / name).read_bytes() for url, name in PAGES.items()})


def run(data: Path, cache: Path | None, transport, stamp="2026-01-01T00:00:00Z", **kw):
    manifest = load_manifest(FIXTURES / "manifest.json")
    fetcher = Fetcher(cache, transport=transport, min_interval=0, sleep=lambda s: None, now=lambda: stamp)
    return manifest, collect(manifest, data, fetcher, **kw)


def snapshot(data: Path) -> dict:
    return {str(p.relative_to(data)): p.read_bytes() for p in sorted(data.rglob("*")) if p.is_file()}


class CollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "data"
        self.cache = Path(self.tmp.name) / "cache"

    def records(self, relative):
        path = self.data / "passages" / relative
        return [json.loads(line) for line in path.read_text("utf-8").splitlines()]

    def test_records_carry_full_provenance(self):
        run(self.data, self.cache, web())
        records = self.records("fix-tei/de-exemplo.lat.jsonl")
        self.assertEqual([r["ref"] for r in records], ["1.pr.1", "1.pr.2", "1.2.1", "1.2.10", "2.1.1"])
        first = records[0]
        self.assertEqual(list(first), FIELD_ORDER)
        self.assertEqual(first["id"], "fix-tei:de-exemplo:lat:1.pr.1")
        self.assertEqual(first["tradition"], "Roman")
        self.assertEqual(first["work"], "De Exemplo")
        self.assertEqual(first["author"], "Fixturius")
        self.assertEqual(first["date"], "c. 1 CE")  # from the fixture's own TEI header
        self.assertEqual(first["citation"], "Fixturius, De Exemplo, 1.pr.1")
        self.assertEqual(first["language"], "lat")
        self.assertEqual(first["kind"], "original")
        self.assertEqual(first["source_url"], "https://example.org/tei/raw/licensed.xml")
        self.assertEqual(first["retrieved_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(first["content_hash"], content_hash(first["text"]))
        self.assertEqual(first["license"], "CC BY-SA 4.0")
        self.assertEqual(first["license_url"], "https://creativecommons.org/licenses/by-sa/4.0/")
        self.assertEqual(first["attribution"], "Fixture Library")
        self.assertEqual(first["topics"], ["architecture", "hydraulics"])
        for record in records + self.records("fix-dcs/krsi.san.jsonl"):
            for key in ("id", "source_url", "retrieved_at", "content_hash", "license", "license_url", "attribution"):
                self.assertTrue(record[key], key)

    def test_source_level_licence_is_used_when_the_file_has_none(self):
        run(self.data, self.cache, web())
        record = self.records("fix-dcs/krsi.san.jsonl")[0]
        self.assertEqual(record["license"], "CC BY 4.0")
        self.assertEqual(record["license_basis"], "statement by the source; quoted in SOURCES.md")
        self.assertEqual(record["work"], "Kṛṣiparāśara")
        self.assertEqual(record["citation"], "KṛṣiPar, 1, 1 (DCS)")

    def test_date_comes_from_the_source_file_or_stays_empty(self):
        manifest, report = run(self.data, self.cache, web())
        # The TEI fixture states a creation date in its header; the DCS fixture states none.
        self.assertIn(b"<creation><date>c. 1 CE</date></creation>", (FIXTURES / "tei_licensed.xml").read_bytes())
        self.assertEqual({r["date"] for r in self.records("fix-tei/de-exemplo.lat.jsonl")}, {"c. 1 CE"})
        self.assertEqual({r["date"] for r in self.records("fix-dcs/krsi.san.jsonl")}, {None})
        self.assertIn('"date":null', (self.data / "passages/fix-dcs/krsi.san.jsonl").read_text("utf-8"))
        path = Path(self.tmp.name) / "SOURCES.md"
        write_sources_md(manifest, report, path)
        rows = {line.split(" | ")[1]: line.split(" | ")[2] for line in path.read_text("utf-8").splitlines() if line.startswith("| fix-")}
        self.assertEqual(rows, {"De Exemplo (`de-exemplo`)": "c. 1 CE", "Kṛṣiparāśara (`krsi`)": "—"})

    def test_unlicensed_material_is_never_written(self):
        _, report = run(self.data, self.cache, web())
        by_id = {s["id"]: s for s in report["sources"]}
        statuses = {(f["language"]): (f["status"], f.get("reason", "")) for f in by_id["fix-tei"]["files"]}
        self.assertEqual(statuses["lat"][0], "ok")
        self.assertEqual(statuses["eng"][0], "skipped")
        self.assertIn("no licence statement", statuses["eng"][1])
        self.assertEqual(statuses["fra"][0], "skipped")
        self.assertEqual(statuses["deu"], ("failed", "HTTP 404"))
        self.assertFalse((self.data / "passages" / "fix-tei" / "de-exemplo.eng.jsonl").exists())
        self.assertFalse((self.data / "passages" / "fix-tei" / "de-exemplo.fra.jsonl").exists())
        # A source whose own licence is not on the permitted list yields nothing.
        self.assertEqual(by_id["fix-unlicensed"]["status"], "nothing collected")
        self.assertFalse((self.data / "passages" / "fix-unlicensed").exists())
        self.assertIn("does not permit redistribution", by_id["fix-unlicensed"]["files"][0]["reason"])

    def test_disabled_sources_and_files_are_reported_not_fetched(self):
        transport = web()
        _, report = run(self.data, self.cache, transport)
        by_id = {s["id"]: s for s in report["sources"]}
        self.assertEqual(by_id["fix-site"]["status"], "not run")
        self.assertIn("host not reachable", by_id["fix-site"]["reason"])
        self.assertEqual(by_id["fix-unlicensed"]["files"][1]["status"], "not run")
        requested = [u for u, _ in transport.requests]
        self.assertFalse(any("blocked.example" in u or "kd6-en" in u for u in requested))

    def test_rerun_is_byte_identical_even_when_the_clock_moves(self):
        run(self.data, None, web(), stamp="2026-01-01T00:00:00Z")
        before = snapshot(self.data)
        run(self.data, None, web(), stamp="2030-06-06T06:06:06Z")
        self.assertEqual(snapshot(self.data), before)

    def test_changed_content_gets_a_new_timestamp_and_hash(self):
        run(self.data, None, web(), stamp="2026-01-01T00:00:00Z")
        changed = web()
        url = "https://example.org/tei/raw/licensed.xml"
        changed.pages[url] = changed.pages[url].replace(b"Calx et harena", b"Calx et sabulum")
        run(self.data, None, changed, stamp="2030-06-06T06:06:06Z")
        records = {r["ref"]: r for r in self.records("fix-tei/de-exemplo.lat.jsonl")}
        self.assertEqual(records["1.2.1"]["retrieved_at"], "2030-06-06T06:06:06Z")
        self.assertIn("sabulum", records["1.2.1"]["text"])
        untouched = self.records("fix-dcs/krsi.san.jsonl")[0]
        self.assertEqual(untouched["retrieved_at"], "2026-01-01T00:00:00Z")

    def test_resume_from_cache_needs_no_network(self):
        run(self.data, self.cache, web())
        before = snapshot(self.data)
        for path in sorted(self.data.rglob("*.jsonl")):
            path.unlink()
        manifest = load_manifest(FIXTURES / "manifest.json")
        fetcher = Fetcher(self.cache, transport=offline_transport, respect_robots=False, min_interval=0)
        collect(manifest, self.data, fetcher)
        after = snapshot(self.data)
        self.assertEqual(
            {k: v for k, v in after.items() if k.startswith("passages/")},
            {k: v for k, v in before.items() if k.startswith("passages/")},
        )

    def test_fetch_log_is_sorted_and_complete(self):
        run(self.data, self.cache, web())
        lines = (self.data / "fetch_log.jsonl").read_text("utf-8").splitlines()
        urls = [json.loads(line)["url"] for line in lines]
        self.assertEqual(urls, sorted(urls))
        self.assertEqual(set(urls), set(PAGES))

    def test_only_runs_the_named_source_and_keeps_the_rest(self):
        run(self.data, self.cache, web())
        _, report = run(self.data, self.cache, web(), only={"fix-dcs"})
        by_id = {s["id"]: s for s in report["sources"]}
        self.assertEqual(by_id["fix-tei"]["records"], 5)
        self.assertTrue((self.data / "passages" / "fix-tei" / "de-exemplo.lat.jsonl").exists())

    def test_sources_md_lists_licences_and_what_was_left_out(self):
        manifest, report = run(self.data, self.cache, web())
        path = Path(self.tmp.name) / "SOURCES.md"
        write_sources_md(manifest, report, path)
        text = path.read_text("utf-8")
        self.assertIn("CC BY-SA 4.0", text)
        self.assertIn("Fixture Library", text)
        self.assertIn("no licence statement", text)
        self.assertIn("Not run here: host not reachable", text)
        self.assertIn("translator's request", text)


class ManifestTests(unittest.TestCase):
    def test_disabled_source_must_give_a_reason(self):
        manifest = json.loads((FIXTURES / "manifest.json").read_text("utf-8"))
        del manifest["sources"][3]["not_run_reason"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            path.write_text(json.dumps(manifest), "utf-8")
            with self.assertRaises(ValueError):
                load_manifest(path)

    def test_a_date_typed_into_the_manifest_is_refused(self):
        manifest = json.loads((FIXTURES / "manifest.json").read_text("utf-8"))
        manifest["sources"][1]["works"][0]["date"] = "c. 6th century CE"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            path.write_text(json.dumps(manifest), "utf-8")
            with self.assertRaisesRegex(ValueError, "may not be typed into the manifest"):
                load_manifest(path)

    def test_committed_dates_are_only_those_a_source_file_states(self):
        project = Path(__file__).resolve().parents[1]
        report = json.loads((project / "data" / "collection_report.json").read_text("utf-8"))
        stated = {
            (source["id"], file["work_id"], file["language"]): file.get("date")
            for source in report["sources"]
            for file in source["files"]
            if file.get("status") == "ok"
        }
        checked = 0
        for path in sorted((project / "data" / "passages").rglob("*.jsonl")):
            for line in path.read_text("utf-8").splitlines():
                record = json.loads(line)
                key = (record["source_id"], record["work_id"], record["language"])
                self.assertEqual(record["date"], stated[key], record["id"])
                checked += 1
        self.assertEqual(checked, report["total_records"])

    def test_project_manifest_is_valid(self):
        project = Path(__file__).resolve().parents[1]
        manifest = load_manifest(project / "manifest.json")
        for source in manifest["sources"]:
            for work in source.get("works", []):
                self.assertNotIn("date", work)
                for file in work["files"]:
                    self.assertTrue(file.get("url") or file.get("path"))
                    self.assertIn(file["kind"], ("original", "translation"))
        self.assertNotIn("@", manifest["user_agent"])


if __name__ == "__main__":
    unittest.main()
