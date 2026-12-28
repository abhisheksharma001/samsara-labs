import json
import tempfile
import unittest
from pathlib import Path

from source_library.catalog import parse_catalog
from source_library.index import build, fold, fts_query, open_index, search, snippet

from . import FIXTURES
from .test_collect import run, web


class FoldTests(unittest.TestCase):
    def test_fold_strips_diacritics_in_every_script(self):
        self.assertEqual(fold("Kṛṣi ἰατρικῆς Pāṇini"), "krsi ιατρικησ panini")  # final sigma folds too

    def test_fts_query_never_passes_operators_through(self):
        self.assertEqual(fts_query('lead OR pipes NEAR(x) "'), '"lead" AND "or" AND "pipes" AND "near" AND "x"')
        self.assertEqual(fts_query("lead pipes", "any"), '"lead" OR "pipes"')
        self.assertEqual(fts_query('"Pulvis Puteolanus"'), '"pulvis puteolanus"')
        self.assertIsNone(fts_query(" *()- "))
        self.assertEqual(fts_query("krsi* vrsti"), '"krsi"* AND "vrsti"')

    def test_snippet_keeps_the_original_spelling(self):
        text = "x" * 300 + " kṛṣikarma " + "y" * 300
        cut = snippet(text, ["krsikarma"], width=60)
        self.assertIn("kṛṣikarma", cut)
        self.assertTrue(cut.startswith("…") and cut.endswith("…"))


class IndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.data = Path(cls.tmp.name) / "data"
        run(cls.data, None, web())
        cls.db = open_index(cls.data)
        cls.addClassCleanup(cls.db.close)

    def ids(self, query, **kw):
        return [record["id"] for record, _ in search(self.db, query, **kw)[1]]

    def test_search_finds_text_regardless_of_diacritics_and_case(self):
        self.assertEqual(self.ids("KRSAKANAM"), ["fix-dcs:krsi:san:krsipar-1-1"])
        self.assertEqual(self.ids("kṛṣakāṇāṃ"), ["fix-dcs:krsi:san:krsipar-1-1"])

    def test_a_word_also_finds_the_compound_it_begins(self):
        # Found with the real client: "krsi" returned nothing on the real data,
        # because Sanskrit writes "kṛṣikarmavivecanam" as one word.
        self.assertEqual(self.ids("krsikarma"), ["fix-dcs:krsi:san:krsipar-1-1"])
        self.assertEqual(self.ids("kṛṣikarma*"), ["fix-dcs:krsi:san:krsipar-1-1"])
        self.assertEqual(self.ids("krsi hitarthaya"), ["fix-dcs:krsi:san:krsipar-1-1"])
        # A phrase in quotes is whole words only.
        self.assertEqual(self.ids('"krsikarma"'), [])
        # Words under three letters are whole words only: "et" is not "etiam", "ca" is not "calx".
        self.assertEqual(self.ids("ca"), [])
        self.assertEqual(self.ids("et"), ["fix-tei:de-exemplo:lat:1.2.1"])
        self.assertEqual(fts_query("krsi et", beginnings=True), '"krsi"* AND "et"')

    def test_whole_word_matches_come_before_word_beginnings(self):
        hits = search(self.db, "pulv puteolanus", match="any")[1]
        self.assertEqual([(r["id"], r["whole_word"]) for r, _ in hits], [("fix-tei:de-exemplo:lat:1.2.10", True)])
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            lines = (self.data / "passages/fix-tei/de-exemplo.lat.jsonl").read_text("utf-8").splitlines()
            texts = ["aquaeductus aquaeductus aquaeductus", "fons et aqua", "aquarum ductus", "nihil"]
            out = []
            for number, text in enumerate(texts):
                record = json.loads(lines[0])
                record.update(id=f"t:{number}", ref=str(number), text=text)
                out.append(json.dumps(record, ensure_ascii=False))
            (data / "passages/t").mkdir(parents=True)
            (data / "passages/t/w.lat.jsonl").write_text("\n".join(out) + "\n", "utf-8")
            db = open_index(data)
            self.addCleanup(db.close)
            total, hits = search(db, "aqua")
            self.assertEqual(total, 3)
            self.assertEqual([(r["id"], r["whole_word"]) for r, _ in hits][0], ("t:1", True))
            self.assertEqual({(r["id"], r["whole_word"]) for r, _ in hits[1:]}, {("t:0", False), ("t:2", False)})
            # Paging keeps that order: the whole-word hit is page one.
            self.assertEqual(search(db, "aqua", limit=1)[1][0][0]["id"], "t:1")
            self.assertNotIn("t:1", [r["id"] for r, _ in search(db, "aqua", limit=2, offset=1)[1]])

    def test_all_any_and_phrase(self):
        self.assertEqual(self.ids("pulvis harena"), [])
        self.assertEqual(
            sorted(self.ids("pulvis harena", match="any")),
            ["fix-tei:de-exemplo:lat:1.2.1", "fix-tei:de-exemplo:lat:1.2.10"],
        )
        self.assertEqual(self.ids('"plumbeis aut tubulis"'), ["fix-tei:de-exemplo:lat:1.pr.2"])
        self.assertEqual(self.ids('"tubulis aut plumbeis"'), [])

    def test_filters(self):
        self.assertEqual(self.ids("liber", language="san"), [])
        self.assertEqual(self.ids("liber", language="lat", tradition="Roman", topic="hydraulics"),
                         ["fix-tei:de-exemplo:lat:2.1.1"])
        self.assertEqual(self.ids("liber", topic="agriculture"), [])
        with self.assertRaises(ValueError):
            search(self.db, "liber", colour="red")

    def test_two_builds_at_once_do_not_break_each_other(self):
        # Found with the real client: four servers started together on a fresh
        # clone, three died ("disk I/O error", "attempt to write a readonly
        # database") because they all built into one shared temporary file.
        import threading

        from source_library import index as index_module

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "index.sqlite"
            first_is_inside, second_is_done = threading.Event(), threading.Event()
            real_fold, errors = index_module.fold, []

            def slow_fold(text):
                if threading.current_thread().name == "first" and not first_is_inside.is_set():
                    first_is_inside.set()
                    second_is_done.wait(10)
                return real_fold(text)

            def first():
                try:
                    build(self.data, target)
                except Exception as error:  # noqa: BLE001
                    errors.append(error)

            index_module.fold = slow_fold
            try:
                thread = threading.Thread(target=first, name="first")
                thread.start()
                self.assertTrue(first_is_inside.wait(10))
                self.assertEqual(build(self.data, target), 7)  # a second build, start to finish
                second_is_done.set()
                thread.join(10)
            finally:
                index_module.fold = real_fold
            self.assertEqual(errors, [])
            db = open_index(self.data, target)
            self.addCleanup(db.close)
            self.assertEqual(db.execute("SELECT count(*) FROM passages").fetchone()[0], 7)
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["index.sqlite"])

    def test_hostile_query_is_harmless(self):
        for query in ('"', "a AND", "text:x", "NEAR(", "'; DROP TABLE passages;--", ""):
            search(self.db, query)
        self.assertEqual(self.db.execute("SELECT count(*) FROM passages").fetchone()[0], 7)

    def test_index_is_read_only_and_rebuilt_when_data_changes(self):
        import sqlite3

        with self.assertRaises(sqlite3.OperationalError):
            self.db.execute("DELETE FROM passages")
        path = self.data / "passages" / "fix-dcs" / "krsi.san.jsonl"
        original = path.read_text("utf-8")
        try:
            path.write_text(original.splitlines()[0] + "\n", "utf-8")
            again = open_index(self.data)
            self.assertEqual(again.execute("SELECT count(*) FROM passages").fetchone()[0], 6)
            again.close()
        finally:
            path.write_text(original, "utf-8")
            build(self.data, self.data / "index.sqlite")


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ideas = parse_catalog((FIXTURES / "CATALOG.md").read_text("utf-8"))

    def test_claims_keep_their_verdict_and_sources(self):
        two = self.ideas[1]
        self.assertEqual((two["key"], two["number"], two["section"]), ("2", 2, "Claims with a source"))
        self.assertEqual(two["ancient_side"], "Pāṇini's Aṣṭādhyāyī")
        self.assertEqual(two["verdict"], "disputed")
        self.assertEqual(two["verdict_note"], "called an oversimplification")
        self.assertEqual(
            two["sources"],
            [
                {"title": "Paper", "url": "https://example.org/p.pdf", "read": "copy of 2026-11-15"},
                {"title": "Wikipedia", "url": "https://example.org/w", "read": "live"},
            ],
        )
        self.assertEqual(two["section_note"], "Sources read on 2026-12-01.")

    def test_no_verdict_is_ever_invented(self):
        research = [i for i in self.ideas if i["section"] == "Ideas to research"]
        self.assertEqual([i["key"] for i in research], ["r1", "r2", "r3"])
        self.assertTrue(all(i["verdict"] is None and i["claim"] is None for i in research))
        self.assertEqual(research[0]["modern_side"], "Lower-carbon concrete")
        # A verdict cell that is not one of the five words is kept as a note only.
        bad = self.ideas[2]
        self.assertIsNone(bad["verdict"])
        self.assertEqual(bad["verdict_note"], "probably fine")

    def test_extra_columns_and_their_links_are_kept(self):
        last = self.ideas[-1]
        self.assertEqual(last["passage_in_the_source_library"], "Vitruvius 8.6.10 (collected 2026-12-27); id x:y")
        self.assertEqual(last["sources"][0]["url"], "https://example.org/v")
        self.assertEqual(last["sources"][0]["read"], "collected 2026-12-27")

    def test_repository_catalog_parses(self):
        catalog = Path(__file__).resolve().parents[3] / "CATALOG.md"
        if not catalog.exists():
            self.skipTest("not inside the samsara-labs repository")
        ideas = parse_catalog(catalog.read_text("utf-8"))
        self.assertGreaterEqual(len(ideas), 11)
        for idea in ideas:
            self.assertTrue(idea["ancient_side"])
            if idea["section"] == "Claims with a source":
                self.assertIsNotNone(idea["verdict"])
                self.assertTrue(idea["sources"])
            else:
                self.assertIsNone(idea["verdict"])


if __name__ == "__main__":
    unittest.main()
