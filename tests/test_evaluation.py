import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from med_evidence import library
from med_evidence.evaluation import evaluate, score

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
DATASET = EXAMPLES / "evaluation.json"


class MetricsTests(unittest.TestCase):
    def test_duplicate_chunks_consume_ranks_but_do_not_inflate_recall(self):
        row = score({"a#1", "b#1"}, ["c#1", "c#1", "b#1", "b#1"])
        self.assertEqual(row, dict(hit=1, first_rank=3, rr=1 / 3, recall=0.5))

    def test_missed_relevant_page(self):
        for ranked in ([], ["a#2"]):
            self.assertEqual(score({"a#1"}, ranked),
                             dict(hit=0, first_rank=None, rr=0, recall=0))

    def test_unanswerable_queries_have_a_separate_metric(self):
        self.assertEqual(score(set(), []), {"empty": True})
        self.assertEqual(score(set(), ["a#1"]), {"empty": False})


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = self.folder / "test.sqlite3"
        self.data = json.loads(DATASET.read_text(encoding="utf-8"))
        library.sync(self.db, EXAMPLES)

    def run_cases(self, cases, k=1):
        path = self.folder / "cases.json"
        path.write_text(json.dumps(dict(documents=self.data["documents"], cases=cases)),
                        encoding="utf-8")
        return evaluate(self.db, path, k)

    def test_macro_average_and_top_k(self):
        cases = [
            {"query": "PixelSpacing", "relevant": {"manual.pdf": [2, 3]}},
            {"query": "图像尺寸不匹配", "relevant": {"manual.pdf": [3]}},
            {"query": "费用报销", "relevant": {}},
            {"query": "图像", "relevant": {}},
        ]
        report = self.run_cases(cases)
        self.assertEqual(report["metrics"], dict(hit_at_k=1, recall_at_k=0.75,
                                                 mrr_at_k=1, empty_rate=0.5))
        self.assertEqual(report["cases"][0]["ranked"], ["manual.pdf#2"])
        self.assertTrue(all(len(row["ranked"]) <= 1 for row in report["cases"]))

    def test_absent_group_is_null(self):
        positive = self.run_cases([{"query": "PixelSpacing", "relevant": {"manual.pdf": [2]}}])
        self.assertIsNone(positive["metrics"]["empty_rate"])
        negative = self.run_cases([{"query": "账号注册", "relevant": {}}])
        self.assertEqual(negative["metrics"], dict(hit_at_k=None, recall_at_k=None,
                                                   mrr_at_k=None, empty_rate=1))

    def test_invalid_dataset_or_k(self):
        valid = self.data["cases"][0]
        for cases in ([], [valid, valid], [{"query": "unknown"}], [None],
                      [{"query": " ", "relevant": {}}],
                      [{"query": "a", "relevant": {"missing.pdf": [1]}}],
                      [{"query": "a", "relevant": {"manual.pdf": [True]}}],
                      [{"query": "a", "relevant": {"manual.pdf": []}}],
                      [{"query": "a", "relevant": {"manual.pdf": [4]}}]):
            with self.subTest(cases=cases), self.assertRaises(ValueError):
                self.run_cases(cases)
        for k in (0, 21):
            with self.assertRaises(ValueError):
                self.run_cases([valid], k)

    def test_mismatched_snapshot_is_rejected(self):
        self.data["documents"]["manual.pdf"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.run_cases(self.data["cases"])

    def test_same_page_number_in_different_documents(self):
        raw = (EXAMPLES / "manual.pdf").read_bytes()
        (self.folder / "manual.pdf").write_bytes(raw)
        (self.folder / "extra.pdf").write_bytes(raw + b"\n")
        self.db = self.folder / "other.sqlite3"
        library.sync(self.db, self.folder)
        with self.assertRaisesRegex(ValueError, "独立内容"):
            self.run_cases(self.data["cases"])
        self.data["documents"] = {f["document"]: f["sha256"]
                                  for f in library.documents(self.db)["files"]}
        report = self.run_cases([{"query": "PixelSpacing",
                                  "relevant": {"manual.pdf": [2], "extra.pdf": [2]}}], k=2)
        self.assertEqual(report["metrics"]["recall_at_k"], 1)
        self.assertEqual(set(report["cases"][0]["ranked"]), {"manual.pdf#2", "extra.pdf#2"})

    def test_ranking_matches_library_with_overlap(self):
        library.sync(self.db, EXAMPLES, chunk_size=60, overlap=10)
        result = evaluate(self.db, DATASET, 3)
        self.assertEqual((result["chunk_size"], result["overlap"]), (60, 10))
        for row in result["cases"]:
            hits = library.query(self.db, row["query"], 3)["hits"]
            self.assertEqual(row["ranked"], [f"manual.pdf#{h['page']}" for h in hits])

    def test_example_cli_summary_and_details(self):
        def run(*flags):
            return json.loads(subprocess.check_output(
                [sys.executable, "-X", "utf8", "-m", "med_evidence", "evaluate",
                 DATASET, "--db", self.db, *flags], cwd=ROOT))

        first = run("-k", "1")
        self.assertNotIn("cases", first)
        self.assertEqual((first["answerable"], first["unanswerable"]), (12, 3))
        self.assertEqual(first["metrics"]["recall_at_k"], 0.75)
        top = run("-k", "3", "--details")
        self.assertEqual(len(top["cases"]), 15)
        self.assertEqual(top["metrics"], dict(hit_at_k=0.916667, recall_at_k=0.916667,
                                              mrr_at_k=0.875, empty_rate=0.666667))
