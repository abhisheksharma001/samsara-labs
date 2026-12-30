import json
import tempfile
import unittest
from pathlib import Path

from source_library.collect import collect, load_manifest, offline_transport
from source_library.fetch import Fetcher
from source_library.records import FIELD_ORDER, PERMITTED_LICENSES, content_hash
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


AES_MANIFEST = {
    "version": 1,
    "sources": [
        {
            "id": "fix-aes", "name": "Fixture AES", "adapter": "aes", "enabled": True,
            "tradition": "Egyptian", "license": "CC BY-SA 4.0",
            "license_evidence": "readme", "attribution": "Fixture Sentences",
            "repo_url": "https://example.org/aes", "base_url": "https://example.org/aes/",
            "companions": {"names": "https://example.org/aed/names.tsv"},
            "passage_starts": ["k.t"], "max_sentences": 12,
            "works": [
                {
                    "work_id": "papyrus-fix", "author": None, "topics": ["medicine"],
                    "select": {"corpus": "fixmed", "object": "Papyrus Fix"},
                    "files": [
                        {"path": "med.json", "language": "egy", "kind": "original", "layer": "transliteration"},
                        {"path": "med.json", "language": "deu", "kind": "translation", "layer": "translation"},
                    ],
                }
            ],
        }
    ],
}
AES_PAGES = {
    "https://example.org/aes/med.json": "aes_sample.json",
    "https://example.org/aed/names.tsv": "aes_names.tsv",
}


class CompanionAndSizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "data"

    def run_aes(self, pages=AES_PAGES, manifest=AES_MANIFEST, **fetcher_kw):
        site = FakeWeb({url: (FIXTURES / name).read_bytes() for url, name in pages.items()})
        fetcher = Fetcher(
            None, transport=site, min_interval=0, sleep=lambda s: None,
            now=lambda: "2026-01-01T00:00:00Z", **fetcher_kw,
        )
        return site, fetcher, collect(manifest, self.data, fetcher)

    def records(self, relative):
        path = self.data / "passages" / relative
        return [json.loads(line) for line in path.read_text("utf-8").splitlines()]

    def test_companion_file_is_fetched_logged_and_used(self):
        _, _, report = self.run_aes()
        german = self.records("fix-aes/papyrus-fix.deu.jsonl")
        egyptian = self.records("fix-aes/papyrus-fix.egy.jsonl")
        self.assertEqual(report["total_records"], 8)
        self.assertEqual(german[0]["work"], "Papyrus Fix")
        self.assertEqual(german[0]["ref"], "2,1-2,2 = Fix 1-2: Heilmittel gegen Husten, lines 2,1-2,2")
        self.assertEqual(german[0]["date"], "NK")  # the file's own `date` field
        self.assertEqual(german[0]["kind"], "translation")
        self.assertEqual(egyptian[0]["kind"], "original")
        # The two languages of one passage share everything in the id but the language.
        self.assertEqual(
            [r["id"].replace(":deu:", ":egy:") for r in german], [r["id"] for r in egyptian]
        )
        for record in german + egyptian:
            self.assertEqual(record["source_url"], "https://example.org/aes/med.json")
            self.assertEqual(record["license"], "CC BY-SA 4.0")
            for key in ("retrieved_at", "content_hash", "license_url", "attribution", "edition"):
                self.assertTrue(record[key], key)
        logged = [json.loads(line)["url"] for line in (self.data / "fetch_log.jsonl").read_text("utf-8").splitlines()]
        self.assertEqual(logged, sorted(AES_PAGES))

    def test_missing_companion_fails_the_file_and_writes_nothing(self):
        pages = {"https://example.org/aes/med.json": "aes_sample.json"}
        _, _, report = self.run_aes(pages=pages)
        files = report["sources"][0]["files"]
        self.assertEqual({f["status"] for f in files}, {"failed"})
        self.assertIn("companion file https://example.org/aed/names.tsv", files[0]["reason"])
        self.assertEqual(report["total_records"], 0)
        self.assertFalse((self.data / "passages" / "fix-aes").exists())

    def test_size_cap_is_per_source_and_never_above_what_the_fetcher_allows(self):
        size = len((FIXTURES / "aes_sample.json").read_bytes())
        small = {**AES_MANIFEST["sources"][0], "max_bytes": size - 1}
        _, fetcher, report = self.run_aes(manifest={"version": 1, "sources": [small]})
        self.assertEqual({f["status"] for f in report["sources"][0]["files"]}, {"failed"})
        self.assertIn("larger than", report["sources"][0]["files"][0]["reason"])
        self.assertEqual(fetcher.max_bytes, 20 * 1024 * 1024)  # put back after the run

        exact = {**AES_MANIFEST["sources"][0], "max_bytes": size}
        _, _, report = self.run_aes(manifest={"version": 1, "sources": [exact]})
        self.assertEqual(report["total_records"], 8)

        # A source cannot raise the cap above the one the fetcher was built with.
        greedy = {**AES_MANIFEST["sources"][0], "max_bytes": 10**9}
        _, _, report = self.run_aes(manifest={"version": 1, "sources": [greedy]}, max_bytes=size - 1)
        self.assertEqual(report["total_records"], 0)

    def test_manifest_refuses_bad_size_caps_and_companions(self):
        base = AES_MANIFEST["sources"][0]
        for change in ({"max_bytes": 0}, {"max_bytes": "big"}, {"max_bytes": True},
                       {"companions": {"names": "http://example.org/plain"}}):
            path = Path(self.tmp.name) / "m.json"
            path.write_text(json.dumps({"version": 1, "sources": [{**base, **change}]}), "utf-8")
            with self.assertRaises(ValueError, msg=str(change)):
                load_manifest(path)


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

    def test_every_committed_passage_has_its_provenance(self):
        project = Path(__file__).resolve().parents[1]
        report = json.loads((project / "data" / "collection_report.json").read_text("utf-8"))
        logged = {
            json.loads(line)["url"]
            for line in (project / "data" / "fetch_log.jsonl").read_text("utf-8").splitlines()
        }
        required = [key for key in FIELD_ORDER if key not in ("author", "date", "edition", "topics")]
        ids = set()
        for path in sorted((project / "data" / "passages").rglob("*.jsonl")):
            for line in path.read_text("utf-8").splitlines():
                record = json.loads(line)
                self.assertEqual(list(record), FIELD_ORDER, path.name)
                for key in required:
                    self.assertTrue(record[key], f"{record['id']}: {key}")
                self.assertIn(record["license"], PERMITTED_LICENSES, record["id"])
                self.assertEqual(record["content_hash"], content_hash(record["text"]), record["id"])
                self.assertIn(record["source_url"], logged, record["id"])  # the fetch is on record
                self.assertRegex(record["retrieved_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
                self.assertNotIn(record["id"], ids)
                ids.add(record["id"])
        self.assertEqual(len(ids), report["total_records"])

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
