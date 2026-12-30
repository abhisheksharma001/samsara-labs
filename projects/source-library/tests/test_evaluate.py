"""The hand-made questions in eval/questions.json, and what the search scores on them."""

import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from source_library.evaluate import FORMS, HALVES, QUESTIONS, first_hit, hit_rate, load_questions, measure, table
from source_library.index import open_index

PROJECT = Path(__file__).resolve().parents[1]


class QuestionFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.document = json.loads(QUESTIONS.read_text("utf-8"))
        cls.questions = cls.document["questions"]

    def test_the_file_says_how_it_was_made(self):
        about = self.document["about"]
        self.assertIn("Hand-made", about["what"])
        self.assertIn("No model judged relevance", about["what"])
        self.assertIn("fixed before anything was measured", about["split"])
        self.assertTrue(about["limits"])
        self.assertEqual(set(about["groups"]), {q["group"] for q in self.questions})

    def test_questions_are_complete_and_numbered(self):
        self.assertGreaterEqual(len(self.questions), 30)
        self.assertEqual([q["n"] for q in self.questions], list(range(1, len(self.questions) + 1)))
        for question in self.questions:
            self.assertEqual(
                set(question), {"n", "half", "group", "question", "keywords", "expected", "passage_says"}
            )
            for key in ("question", "keywords", "passage_says"):
                self.assertTrue(question[key].strip(), (question["n"], key))
            self.assertTrue(question["expected"], question["n"])
            self.assertEqual(len(set(question["expected"])), len(question["expected"]), question["n"])
            self.assertNotEqual(question["question"], question["keywords"])
        self.assertEqual(len({q["question"] for q in self.questions}), len(self.questions))

    def test_the_split_is_odd_and_even_and_the_halves_are_alike(self):
        for question in self.questions:
            self.assertEqual(question["half"], HALVES[0] if question["n"] % 2 else HALVES[1], question["n"])
        by_half = {half: Counter(q["group"] for q in self.questions if q["half"] == half) for half in HALVES}
        self.assertEqual(by_half[HALVES[0]], by_half[HALVES[1]])

    def test_every_expected_passage_is_in_the_committed_data(self):
        ids = set()
        for path in (PROJECT / "data" / "passages").rglob("*.jsonl"):
            with path.open(encoding="utf-8") as handle:
                ids.update(json.loads(line)["id"] for line in handle)
        missing = [(q["n"], pid) for q in self.questions for pid in q["expected"] if pid not in ids]
        self.assertEqual(missing, [])


class HitRateTests(unittest.TestCase):
    def test_hit_rate_counts_positions_up_to_the_cut(self):
        rows = [{"position": 1}, {"position": 5}, {"position": 6}, {"position": 10}, {"position": None}]
        self.assertEqual(hit_rate(rows, 5), (2, 5))
        self.assertEqual(hit_rate(rows, 10), (4, 5))
        self.assertEqual(hit_rate([], 5), (0, 0))


class MeasuredTests(unittest.TestCase):
    """The numbers the README reports, measured again on the committed data."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.db = open_index(PROJECT / "data", Path(cls.tmp.name) / "index.sqlite")
        cls.addClassCleanup(cls.db.close)
        cls.questions = load_questions()
        cls.results = {match: measure(cls.db, cls.questions, match) for match in ("all", "best", "any")}

    def rate(self, match, at, half="held-out", form=None):
        rows = [r for r in self.results[match] if r["half"] == half and form in (None, r["form"])]
        return hit_rate(rows, at)

    def test_each_question_is_asked_both_ways(self):
        self.assertEqual(len(self.results["best"]), len(self.questions) * len(FORMS))
        self.assertEqual({row["form"] for row in self.results["best"]}, set(FORMS))

    def test_first_hit_is_the_position_of_an_expected_passage(self):
        lead = "perseus-latin:vitruvius-de-architectura:eng:8.6.10"
        self.assertEqual(first_hit(self.db, "lead pipes", [lead], "all"), 1)
        self.assertIsNone(first_hit(self.db, "lead pipes", ["no-such-passage"], "all"))

    def test_best_finds_what_all_does_and_far_more(self):
        # Every word first: a question that "all" answers in the first ten, "best" answers too.
        best = {(r["n"], r["form"]): r["position"] for r in self.results["best"]}
        for row in self.results["all"]:
            if row["position"]:
                self.assertEqual(best[(row["n"], row["form"])], row["position"], row["query"])
        # With "all" a question typed as a sentence finds nothing at all.
        for half in HALVES:
            self.assertEqual(self.rate("all", 10, half, "question")[0], 0)
        # Floors a little under what was measured on 2026-12-28 (held-out: 75 and 81 of 98).
        hits, tries = self.rate("best", 5)
        self.assertEqual(tries, 98)
        self.assertGreaterEqual(hits, 70)
        self.assertGreaterEqual(self.rate("best", 10)[0], 76)
        self.assertGreaterEqual(self.rate("best", 5)[0], self.rate("all", 5)[0] + 40)

    def test_the_readme_reports_these_numbers(self):
        readme = (PROJECT / "README.md").read_text("utf-8")
        for half in HALVES:
            for form, label in (("question", "As a sentence"), ("keywords", "As keywords"), (None, "Both")):
                cells = [f"{half.capitalize()} half", label]
                for match in ("all", "best"):
                    for at in (5, 10):
                        hits, tries = self.rate(match, at, half, form)
                        cells.append(f"{hits}/{tries}")
                line = "| " + " | ".join(cells) + " |"
                self.assertTrue(line in readme, f"README.md does not have this measured row: {line}")

    def test_the_readme_reports_what_any_scores_now(self):
        # "any" was not chosen. Its numbers moved once, when a word typed twice began to be asked once.
        readme = (PROJECT / "README.md").read_text("utf-8")
        (at_5, tries), (at_10, _) = self.rate("any", 5), self.rate("any", 10)
        sentence = f"it now scores {at_5}/{tries} at 5 and {at_10}/{tries} at 10 on the held-out half"
        self.assertTrue(sentence in readme, f"README.md does not say of match 'any': {sentence}")

    def test_table_prints_every_half_and_way_of_matching(self):
        text = table(self.results)
        for word in ("development half", "held-out half", "all:", "best:", "as a sentence", "cross-language"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
