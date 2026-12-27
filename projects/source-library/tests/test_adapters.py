import unittest

from source_library.adapters import ADAPTERS, Skip
from source_library.records import license_from_url, natural_key, normalize_text, slug, source_page

from . import FIXTURES


def parse(adapter, fixture, work=None, file=None):
    body = (FIXTURES / fixture).read_bytes()
    return ADAPTERS[adapter].parse(body, {}, work or {}, file or {})


class TeiTests(unittest.TestCase):
    def test_passages_refs_and_header_facts(self):
        parsed = parse("tei_cts", "tei_licensed.xml")
        self.assertEqual([p.ref for p in parsed.passages], ["1.pr.1", "1.pr.2", "1.2.1", "1.2.10", "2.1.1"])
        self.assertEqual(parsed.work, "De Exemplo")
        self.assertEqual(parsed.author, "Fixturius")
        self.assertEqual(parsed.edition, "A. Editor, Teubner, Leipzig, 1912")
        self.assertEqual(parsed.license, "CC BY-SA 4.0")
        self.assertEqual(parsed.license_url, "https://creativecommons.org/licenses/by-sa/4.0/")

    def test_notes_are_dropped_and_entities_resolved(self):
        parsed = parse("tei_cts", "tei_licensed.xml")
        first = normalize_text(parsed.passages[0].text)
        self.assertEqual(first, "Aqua ducitur per canales—structiles.")
        second = normalize_text(parsed.passages[1].text)
        self.assertEqual(second, "Fistulis plumbeis aut tubulis fictilibus.\nAltera paragraphus.")

    def test_file_without_licence_is_skipped(self):
        with self.assertRaises(Skip) as caught:
            parse("tei_cts", "tei_no_licence.xml")
        self.assertIn("no licence statement", str(caught.exception))

    def test_noncommercial_licence_is_skipped(self):
        with self.assertRaises(Skip) as caught:
            parse("tei_cts", "tei_noncommercial.xml")
        self.assertIn("NC", str(caught.exception))

    def test_select_keeps_only_wanted_refs(self):
        parsed = parse("tei_cts", "tei_licensed.xml", work={"select": {"ref_prefixes": ["1.2."]}})
        self.assertEqual([p.ref for p in parsed.passages], ["1.2.1", "1.2.10"])

    def test_broken_xml_is_skipped_not_crashed(self):
        with self.assertRaises(Skip):
            ADAPTERS["tei_cts"].parse(b"<TEI><unclosed>", {}, {}, {})


class BilaraTests(unittest.TestCase):
    def test_segments_group_into_paragraphs(self):
        parsed = parse("bilara", "bilara_root.json")
        self.assertEqual([p.ref for p in parsed.passages], ["pli-tv-kd6:0", "pli-tv-kd6:1.1", "pli-tv-kd6:1.2"])
        self.assertEqual(
            parsed.passages[2].text,
            "Anujānāmi, bhikkhave, pañca bhesajjāni. Sappi, navanītaṁ, telaṁ, madhu, phāṇitaṁ.",
        )

    def test_not_json_is_skipped(self):
        with self.assertRaises(Skip):
            ADAPTERS["bilara"].parse(b"<html>", {}, {}, {})


class ConlluTests(unittest.TestCase):
    def test_lines_of_one_verse_are_joined(self):
        parsed = parse("conllu", "dcs_sample.conllu")
        self.assertEqual(parsed.work, "Kṛṣiparāśara")
        self.assertEqual([p.ref for p in parsed.passages], ["KṛṣiPar, 1, 1", "KṛṣiPar, 1, 2"])
        self.assertEqual(
            parsed.passages[0].text,
            "prajāpatiṃ namaskṛtya kṛṣikarmavivecanam\nkṛṣakāṇāṃ hitārthāya brūte ṛṣiparāśaraḥ",
        )

    def test_other_text_is_skipped(self):
        with self.assertRaises(Skip):
            ADAPTERS["conllu"].parse(b"1\tword\n", {}, {}, {})


class KanripoTests(unittest.TestCase):
    def test_one_passage_per_page(self):
        parsed = parse("kanripo", "kanripo_sample.txt")
        self.assertEqual(parsed.work, "九章算術")
        self.assertEqual([p.ref for p in parsed.passages], ["001-1a", "001-1b"])
        self.assertIn("今有田廣十五步從十六步問爲田幾何", parsed.passages[0].text)
        self.assertNotIn("¶", parsed.passages[0].text)
        self.assertEqual(parsed.passages[1].text, "術曰廣從步數相乘得積步")
        self.assertEqual(parsed.edition, "Kanripo base edition SBCK")


class HtmlTests(unittest.TestCase):
    def test_paragraphs_inside_container_only(self):
        file = {"container": {"tag": "div", "attr": "class", "value": "mw-parser-output"}}
        parsed = parse("html_page", "page.html", file=file)
        texts = [normalize_text(p.text) for p in parsed.passages]
        self.assertEqual(
            texts,
            [
                "First paragraph & its emphasis.",
                "Second paragraph\nwith a line break.",
                "Nested third paragraph.",
            ],
        )
        self.assertEqual([p.ref for p in parsed.passages], ["1", "2", "3"])
        self.assertEqual(parsed.extra["page_title"], "Sample text - Example Library")

    def test_missing_container_is_skipped(self):
        file = {"container": {"tag": "div", "attr": "id", "value": "nope"}}
        with self.assertRaises(Skip):
            parse("html_page", "page.html", file=file)


class RecordHelperTests(unittest.TestCase):
    def test_license_urls(self):
        self.assertEqual(license_from_url("https://creativecommons.org/publicdomain/zero/1.0/"), "CC0 1.0")
        self.assertEqual(license_from_url("http://creativecommons.org/licenses/by/4.0"), "CC BY 4.0")
        self.assertIsNone(license_from_url("https://creativecommons.org/licenses/by-nc/4.0/"))
        self.assertIsNone(license_from_url("https://creativecommons.org/licenses/by-nd/4.0/"))
        self.assertIsNone(license_from_url("https://example.org/terms"))
        self.assertIsNone(license_from_url(None))

    def test_source_page_for_github_raw_urls(self):
        self.assertEqual(
            source_page("https://raw.githubusercontent.com/o/r/abc123/data/a%20b.xml"),
            "https://github.com/o/r/blob/abc123/data/a%20b.xml",
        )
        self.assertEqual(source_page("https://example.org/t/1"), "https://example.org/t/1")

    def test_slug_and_natural_order(self):
        self.assertEqual(slug("KṛṣiPar, 1, 2"), "krsipar-1-2")
        self.assertEqual(slug("1.pr.10"), "1.pr.10")
        self.assertLess(natural_key("1.9"), natural_key("1.10"))


if __name__ == "__main__":
    unittest.main()
