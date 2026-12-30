import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from source_library.catalog import parse_catalog
from source_library.index import (
    MAX_QUERY_CHARS,
    STOP_WORDS,
    QueryTooLong,
    UnknownFilterValue,
    build,
    counted_words,
    fold,
    fts_query,
    main,
    open_index,
    resolve_traditions,
    resolve_value,
    resolve_works,
    search,
    snippet,
    words_nowhere,
)
from source_library.records import cite_as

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
        self.assertEqual(self.ids("krsi hitarthaya", match="all"), ["fix-dcs:krsi:san:krsipar-1-1"])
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
            # The snippet shows the whole word when there is one, not the first look-alike.
            long = "aquatiles pisces " + "x " * 200 + "sine aqua nihil"
            self.assertIn("sine aqua nihil", snippet(long, ["aqua"]))
            self.assertNotIn("aquatiles", snippet(long, ["aqua"]))
            self.assertTrue(snippet("aquatiles pisces", ["aqua"]).startswith("aquatiles"))
            self.assertTrue(snippet("in aquaeductu", ["quaed"]).startswith("in aquaeductu"))
            # Paging keeps that order: the whole-word hit is page one.
            self.assertEqual(search(db, "aqua", limit=1)[1][0][0]["id"], "t:1")
            self.assertNotIn("t:1", [r["id"] for r, _ in search(db, "aqua", limit=2, offset=1)[1]])

    def test_best_puts_every_word_first_then_most_words(self):
        # The passage with both words is first, as with match="all"; the passage
        # with one of them follows and says which.
        hits = search(self.db, "krsi hitarthaya")[1]
        self.assertEqual(
            [(r["id"], r["every_word"], r["words_missing"]) for r, _ in hits],
            [("fix-dcs:krsi:san:krsipar-1-1", True, []), ("fix-dcs:krsi:san:krsipar-1-2", False, ["hitarthaya"])],
        )
        self.assertEqual(hits[1][0]["words_found"], ["krsi"])
        # No passage holds both words: "all" finds nothing, "best" shows the two that hold one.
        self.assertEqual(search(self.db, "pulvis harena", match="all"), (0, []))
        total, hits = search(self.db, "pulvis harena")
        self.assertEqual(total, 2)
        self.assertEqual(
            {(r["id"], r["every_word"], tuple(r["words_found"])) for r, _ in hits},
            {("fix-tei:de-exemplo:lat:1.2.10", False, ("pulvis",)), ("fix-tei:de-exemplo:lat:1.2.1", False, ("harena",))},
        )
        # More of the words comes before fewer.
        self.assertEqual(
            self.ids("pulvis calx harena"), ["fix-tei:de-exemplo:lat:1.2.1", "fix-tei:de-exemplo:lat:1.2.10"]
        )
        # Also where relevance alone says otherwise: the verse holds the rarest
        # word, the Latin passage two of the three (one of them in its title).
        hits = search(self.db, "altera exemplo hitarthaya")[1]
        self.assertEqual(
            [(r["id"], r["words_found"]) for r, _ in hits[:2]],
            [
                ("fix-tei:de-exemplo:lat:1.pr.2", ["altera", "exemplo"]),
                ("fix-dcs:krsi:san:krsipar-1-1", ["hitarthaya"]),
            ],
        )
        self.assertLess(hits[1][1], hits[0][1])  # lower rank is the better match on relevance alone
        # One word, or a phrase in quotes, is the same search as "all".
        self.assertEqual(self.ids("krsi"), self.ids("krsi", match="all"))
        self.assertEqual(self.ids('"pulvis harena"'), [])
        self.assertEqual(self.ids('"plumbeis aut tubulis"'), ["fix-tei:de-exemplo:lat:1.pr.2"])
        # Filters and paging apply to the whole list.
        self.assertEqual(self.ids("pulvis calx harena", limit=1, offset=1), ["fix-tei:de-exemplo:lat:1.2.10"])
        self.assertEqual(search(self.db, "pulvis calx harena", language="san"), (0, []))
        with self.assertRaisesRegex(ValueError, "best, all, any"):
            search(self.db, "pulvis", match="fuzzy")

    def test_best_does_not_count_function_words(self):
        question = "What is the pulvis of the harena?"
        self.assertEqual(counted_words(question), (["pulvis", "harena"], ["what", "is", "the", "of"]))
        self.assertEqual(self.ids(question), self.ids("pulvis harena"))
        self.assertEqual(search(self.db, question, match="all")[0], 0)
        # Nothing but function words: then they all count.
        self.assertEqual(counted_words("to be or not to be"), (["to", "be", "or", "not"], []))
        # A word that no passage holds is reported, and does not empty the result.
        self.assertEqual(words_nowhere(self.db, ["pulvis", "pozzolana", "ca", "krsi"]), ["pozzolana", "ca"])
        self.assertEqual(self.ids("pulvis pozzolana"), ["fix-tei:de-exemplo:lat:1.2.10"])
        self.assertEqual(search(self.db, "pozzolana zeolite"), (0, []))
        # The list is folded like every query, and keeps the words that are
        # function words in German but ordinary words in English, and the reverse.
        self.assertEqual({word for word in STOP_WORDS if fold(word) != word}, set())
        for word in ("the", "which", "der", "uber", "fur", "welche"):
            self.assertIn(word, STOP_WORDS)
        for word in ("die", "man", "war", "after"):
            self.assertNotIn(word, STOP_WORDS)

    def test_all_any_and_phrase(self):
        self.assertEqual(self.ids("pulvis harena", match="all"), [])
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

    def test_tradition_filter_ignores_case_and_diacritics(self):
        self.assertEqual(resolve_traditions(self.db, "indian"), ["Indian (Sanskrit)"])
        self.assertEqual(resolve_traditions(self.db, "SANSKRIT"), ["Indian (Sanskrit)"])
        self.assertEqual(resolve_traditions(self.db, "Indian (Sanskrit)"), ["Indian (Sanskrit)"])
        self.assertEqual(resolve_traditions(self.db, "rom"), ["Roman"])
        self.assertEqual(self.ids("liber", tradition="roman"), ["fix-tei:de-exemplo:lat:2.1.1"])
        self.assertEqual(self.ids("liber", tradition="sanskrit"), [])
        with self.assertRaisesRegex(UnknownFilterValue, "The dataset has: Indian \\(Sanskrit\\), Roman"):
            search(self.db, "liber", tradition="martian")

    def test_work_filter_takes_a_title_an_author_or_an_id(self):
        self.assertEqual(resolve_works(self.db, "krsi"), ["krsi"])
        self.assertEqual(resolve_works(self.db, "Kṛṣiparāśara"), ["krsi"])
        self.assertEqual(resolve_works(self.db, "krsiparasara"), ["krsi"])
        self.assertEqual(resolve_works(self.db, "FIXTURIUS"), ["de-exemplo"])
        self.assertEqual(resolve_works(self.db, "de exemplo"), ["de-exemplo"])
        # "et" occurs in both works; the work filter keeps one of them.
        self.assertEqual(self.ids("vipra* calx", match="any", work="Fixturius"), ["fix-tei:de-exemplo:lat:1.2.1"])
        self.assertEqual(self.ids("vipra* calx", match="any", work="kṛṣi"), ["fix-dcs:krsi:san:krsipar-1-2"])
        with self.assertRaisesRegex(UnknownFilterValue, "The work_ids are: de-exemplo, krsi"):
            search(self.db, "calx", work="Almagest")

    def test_citation_string_is_fixed(self):
        record = search(self.db, "plumbeis")[1][0][0]
        self.assertEqual(
            cite_as(record),
            "Fixturius, De Exemplo, 1.pr.2. Edition: A. Editor, Teubner, Leipzig, 1912. Fixture Library. "
            "https://example.org/tei/raw/licensed.xml (retrieved 2026-01-01T00:00:00Z; CC BY-SA 4.0). "
            "Passage id fix-tei:de-exemplo:lat:1.pr.2.",
        )
        record = search(self.db, "caturvedantago")[1][0][0]
        self.assertEqual(
            cite_as(record),
            "KṛṣiPar, 1, 2 (DCS). Fixture Corpus. "
            "https://example.org/dcs/K%E1%B9%9B%E1%B9%A3i%20par%2C%201.conllu "
            "(retrieved 2026-01-01T00:00:00Z; CC BY 4.0). Passage id fix-dcs:krsi:san:krsipar-1-2.",
        )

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

    def test_a_word_typed_twice_is_asked_once(self):
        # Found by timing the real data: SQLite took 9 s for "the" typed 250 times
        # and 10 s for "water" typed 3,000 times, the square of the count.
        self.assertEqual(fts_query("pulvis PULVIS harena pulvis"), '"pulvis" AND "harena"')
        self.assertEqual(fts_query("pulvis harena pulvis", "any", beginnings=True), '"pulvis"* OR "harena"*')
        self.assertEqual(fts_query('"pulvis pulvis"'), '"pulvis pulvis"')  # a phrase keeps every word
        for match in ("best", "all", "any"):
            self.assertEqual(self.ids("pulvis pulvis pulvis", match=match), self.ids("pulvis", match=match))

    def test_a_query_longer_than_the_limit_is_refused(self):
        longest = ("pulvis " * 143)[:MAX_QUERY_CHARS]
        self.assertEqual((len(longest), MAX_QUERY_CHARS), (1000, 1000))
        self.assertEqual(self.ids(longest), ["fix-tei:de-exemplo:lat:1.2.10"])
        with self.assertRaisesRegex(QueryTooLong, "1,001 characters long; the limit is 1,000"):
            search(self.db, longest + "x")
        self.assertTrue(issubclass(QueryTooLong, ValueError))

    def test_the_command_line_searches_and_refuses_a_query_that_is_too_long(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            run(data, None, web())
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(main(["--data", str(data), "pulvis", "puteolanus"]), 0)
                self.assertEqual(main(["--data", str(data), "pulvis " * 200]), 2)
            self.assertIn("indexed 7 passages", out.getvalue())
            self.assertIn("1 matches\n\nfix-tei:de-exemplo:lat:1.2.10\n", out.getvalue())
            self.assertIn("The query is 1,400 characters long; the limit is 1,000.", err.getvalue())

    def test_a_filter_value_the_dataset_lacks_is_an_error_that_lists_what_it_has(self):
        # Found with the real client: language="english" answered with no
        # results and no word of why, as if the library held nothing.
        self.assertEqual(self.ids("liber", language="LAT"), ["fix-tei:de-exemplo:lat:2.1.1"])
        self.assertEqual(
            self.ids("liber", topic="Hydraulics", source_id="FIX-TEI", work_id="De-Exemplo", kind="Original"),
            ["fix-tei:de-exemplo:lat:2.1.1"],
        )
        for filters, listed in (
            ({"language": "latin"}, "No passage has the language 'latin'. The dataset has: lat, san."),
            ({"topic": "alchemy"}, "The dataset has: agriculture, architecture, hydraulics."),
            ({"source_id": "perseus"}, "The dataset has: fix-dcs, fix-tei."),
            ({"work_id": "almagest"}, "No passage has the work_id 'almagest'. The dataset has: de-exemplo, krsi."),
            ({"kind": "summary"}, "The dataset has: original."),
        ):
            with self.assertRaises(UnknownFilterValue) as caught:
                search(self.db, "liber", **filters)
            self.assertIn(listed, str(caught.exception))
        # work_id is exact. A name is what the work filter takes, and the error says so.
        with self.assertRaisesRegex(UnknownFilterValue, "work='fixturius' finds: de-exemplo"):
            search(self.db, "liber", work_id="fixturius")
        self.assertEqual(resolve_value(self.db, "language", " San "), "san")
        with self.assertRaises(ValueError):
            resolve_value(self.db, "text", "x")  # not a column to filter by

    def test_an_error_repeats_no_more_of_a_value_than_it_needs(self):
        for filters in ({"tradition": "m" * 5000}, {"work": "m" * 5000}, {"language": "m" * 5000}):
            with self.assertRaises(UnknownFilterValue) as caught:
                search(self.db, "liber", **filters)
            self.assertLess(len(str(caught.exception)), 300)
            self.assertIn("m" * 60 + "…", str(caught.exception))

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


class CommittedDataSearchTests(unittest.TestCase):
    """What a researcher types first, against the passages committed in data/."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        project = Path(__file__).resolve().parents[1]
        # The index goes to a temporary folder, so the test writes nothing in the repository.
        cls.db = open_index(project / "data", Path(cls.tmp.name) / "index.sqlite")
        cls.addClassCleanup(cls.db.close)

    def test_krsi_finds_krsi(self):
        total, hits = search(self.db, "krsi")
        self.assertGreater(total, 100)
        for record, _ in hits:
            self.assertIn("krsi", fold(record["text"] + " " + record["work"]))
        self.assertIn("kṛṣi", " ".join(record["text"] for record, _ in hits))

    def test_susruta_finds_susruta(self):
        total, hits = search(self.db, "susruta", limit=5)
        self.assertGreater(total, 2000)  # the four passages that name him, then his whole Sūtrasthāna
        first, _ = hits[0]
        self.assertTrue(first["whole_word"])
        self.assertIn("suśruta", first["text"])
        self.assertEqual({record["work"] for record, _ in hits}, {"Suśrutasaṃhitā, Sūtrasthāna"})

    def test_filter_by_civilisation_and_by_work(self):
        total_all, _ = search(self.db, "aqua")
        total_roman, hits = search(self.db, "aqua", tradition="roman")
        self.assertEqual({record["tradition"] for record, _ in hits}, {"Roman"})
        self.assertEqual(total_all, total_roman)  # only the Latin text has the Latin word
        self.assertEqual(search(self.db, "aqua", tradition="greek")[0], 0)
        self.assertEqual(
            resolve_traditions(self.db, "indian"), ["Indian (Sanskrit)", "Indian Buddhist (Pali)"]
        )
        self.assertEqual(resolve_works(self.db, "susruta"), ["susrutasamhita-sutrasthana"])
        self.assertEqual(resolve_works(self.db, "Vitruvius"), ["vitruvius-de-architectura"])
        self.assertEqual(len(resolve_works(self.db, "hippocrates")), 20)
        total, hits = search(self.db, "vrana", work="Suśruta")
        self.assertGreater(total, 0)
        self.assertEqual({record["work_id"] for record, _ in hits}, {"susrutasamhita-sutrasthana"})
        self.assertEqual(search(self.db, "vrana", work="Vitruvius")[0], 0)


    def test_a_question_typed_as_a_sentence_finds_its_passage(self):
        # Found with eval/questions.json: with match="all" no question asked as a
        # sentence found anything, because no passage holds "in", "what" and "should".
        question = "In what proportion should sand and lime be mixed for mortar?"
        self.assertEqual(search(self.db, question, match="all")[0], 0)
        total, hits = search(self.db, question, limit=5)
        self.assertGreater(total, 100)
        self.assertIn("perseus-latin:vitruvius-de-architectura:eng:2.5.1", [record["id"] for record, _ in hits])
        for record, _ in hits:
            self.assertFalse(record["every_word"])
            self.assertTrue(record["words_found"])
            self.assertEqual(
                sorted(record["words_found"] + record["words_missing"]),
                sorted(["proportion", "sand", "lime", "mixed", "mortar"]),
            )

    def test_egyptian_recipes_are_found_by_their_german_translation(self):
        self.assertEqual(resolve_traditions(self.db, "egyptian"), ["Egyptian"])
        total, hits = search(self.db, "Honig", tradition="egyptian", limit=5)
        self.assertGreater(total, 300)
        self.assertEqual({record["language"] for record, _ in hits}, {"deu"})
        for record, _ in hits:
            self.assertEqual(record["license"], "CC BY-SA 4.0")
            self.assertIn(record["date"], {"MK & SIP", "NK", "TIP - Roman times"})  # the file's own field
            self.assertIn("Edited and translated by", record["edition"])
        # The name of the section is part of the reference, so a remedy that only
        # says "another one" is still found by what its section treats.
        total, hits = search(self.db, "Husten Honig", work="Papyrus Ebers")
        self.assertGreater(total, 5)
        by_title_only = [
            record for record, _ in hits if "Husten" in record["ref"] and "Husten" not in record["text"]
        ]
        self.assertGreater(len(by_title_only), 3)
        # Every German passage has its transliteration under the same reference.
        german = self.db.execute(
            "SELECT work_id, ref FROM passages WHERE source_id = 'aes' AND language = 'deu'"
        ).fetchall()
        egyptian = set(
            self.db.execute(
                "SELECT work_id, ref FROM passages WHERE source_id = 'aes' AND language = 'egy'"
            ).fetchall()
        )
        self.assertGreater(len(german), 1400)
        self.assertTrue(set(german) <= egyptian)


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
