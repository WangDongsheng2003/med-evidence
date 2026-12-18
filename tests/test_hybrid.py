from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from med_evidence import library
from med_evidence.__main__ import main
from med_evidence.evaluation import evaluate
from med_evidence.hybrid import HybridSearch, fuse
from med_evidence.index import Match
from med_evidence.vectors import VectorSearch, embed

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class FusionTests(unittest.TestCase):
    def test_only_positions_contribute(self):
        keyword = [Match("a", 10000), Match("b", 0.01)]
        vectors = [Match("c", 0.99), Match("b", 0.02)]
        results = fuse(keyword, vectors)
        self.assertEqual([hit.key for hit in results], ["b", "a", "c"])
        self.assertAlmostEqual(results[0].score, 2 / 62)
        self.assertAlmostEqual(results[1].score, 1 / 61)
        self.assertEqual((results[0].bm25_rank, results[0].vector_rank), (2, 2))
        self.assertIsNone(results[1].vector_rank)
        self.assertIsNone(results[2].bm25_rank)

    def test_duplicate_in_one_list_counts_once_and_ties_prefer_bm25(self):
        a, b = Match("a", 1), Match("b", 1)
        results = fuse([b, a, b], [a, b])
        self.assertEqual([r.key for r in results], ["b", "a"])
        self.assertEqual(results[0].score, results[1].score)
        self.assertEqual(results[0].bm25_rank, 1)

    def test_empty_routes(self):
        self.assertEqual(fuse([], []), [])
        matches = [Match("b", 4), Match("a", 3)]
        for route in (fuse(matches, []), fuse([], matches)):
            self.assertEqual([hit.key for hit in route], ["b", "a"])

    def test_depth_and_limits(self):
        vector = Mock(return_value=[])
        with patch("med_evidence.hybrid.search_index", return_value=[]) as lexical:
            for k, depth in ((1, 10), (15, 15)):
                HybridSearch(vector)(None, "abc", k)
                for search in (lexical, vector):
                    search.assert_called_with(None, "abc", depth)
        for invalid in (0, True, 21):
            with self.assertRaises(ValueError):
                HybridSearch(vector, invalid)
        for text, k in (("", 1), ("abc", 3), ("abc", 0), ("abc", 21)):
            with self.assertRaises(ValueError):
                HybridSearch(vector, 2)(None, text, k)


class HybridTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "index.sqlite3"
        self.encoder = Mock(key="fixed", encode=Mock(return_value=[1, 0]))
        library.sync(self.db, EXAMPLES, chunk_size=60, overlap=10)
        embed(self.db, self.encoder)
        self.vector = VectorSearch(self.encoder, min_score=0.5)

    def test_filter_only_affects_vector_route_and_can_return_empty(self):
        self.encoder.encode.return_value = [-1, 0]
        hybrid = HybridSearch(self.vector)
        result = library.query(self.db, "PixelSpacing", 1, search=hybrid)
        hit = result["hits"][0]
        self.assertEqual((hit["page"], hit["bm25_rank"], hit["vector_rank"]), (2, 1, None))
        self.assertIn("PixelSpacing", library.show(self.db, hit["evidence_id"])["text"])
        self.assertEqual(library.query(self.db, "费用报销", search=hybrid)["hits"], [])

    def test_missing_vectors_are_not_silently_ignored(self):
        self.encoder.key = "changed"
        with self.assertRaisesRegex(ValueError, "embed"):
            library.query(self.db, "PixelSpacing", search=HybridSearch(self.vector))

    def test_page_limit_before_final_cutoff_and_candidate_depth(self):
        text = "费用报销"
        raw = library.query(self.db, text, 2, search=HybridSearch(self.vector))["hits"]
        self.assertEqual([hit["page"] for hit in raw], [1, 1])
        self.assertIsNone(raw[0]["bm25_rank"])
        shallow = HybridSearch(self.vector, 2, one_per_page=True)
        deep = HybridSearch(self.vector, 20, one_per_page=True)
        self.assertEqual(len(library.query(self.db, text, 2, search=shallow)["hits"]), 1)
        hits = library.query(self.db, text, 2, search=deep)["hits"]
        self.assertEqual([hit["page"] for hit in hits], [1, 2])
        self.assertGreater(hits[1]["vector_rank"], 2)

    def test_page_limit_preserves_same_number_in_other_documents(self):
        source = self.root / "pdfs"
        source.mkdir()
        original = (EXAMPLES / "manual.pdf").read_bytes()
        (source / "a.pdf").write_bytes(original)
        (source / "b.pdf").write_bytes(original + b"\n")
        db = self.root / "two.sqlite3"
        library.sync(db, source)
        embed(db, self.encoder)
        search = HybridSearch(self.vector, one_per_page=True)
        hits = library.query(db, "费用报销", 10, search=search)["hits"]
        first_pages = [hit["sources"][0] for hit in hits if hit["page"] == 1]
        self.assertEqual(first_pages, ["a.pdf", "b.pdf"])

    def test_evaluate_and_query_use_same_order(self):
        search = HybridSearch(self.vector, 8, one_per_page=True)
        result = evaluate(self.db, EXAMPLES / "evaluation.json", 3, search=search)
        for case in result["cases"]:
            hits = library.query(self.db, case["query"], 3, search=search)["hits"]
            self.assertEqual(case["ranked"], [f"manual.pdf#{h['page']}" for h in hits])

    def test_cli_options_and_invalid_combinations(self):
        def run(*args):
            output = StringIO()
            with patch("sys.argv", ["med_evidence", *args, "--db", str(self.db)]), redirect_stdout(output):
                main()
            return json.loads(output.getvalue())

        with patch("med_evidence.__main__.LocalEncoder", return_value=self.encoder):
            options = ("--model-dir", "test", "--hybrid", "--candidates", "8", "--one-per-page")
            query = run("query", "PixelSpacing", *options)
            report = run("evaluate", str(EXAMPLES / "evaluation.json"), *options)
            for result in (query, report):
                self.assertEqual(result["method"], "rrf")
                self.assertEqual(result["rrf_constant"], 60)
                self.assertEqual(result["candidates"], 8)
                self.assertTrue(result["one_per_page"])
            self.assertIn("vector_rank", query["hits"][0])
            for bad in (["--hybrid"], ["--candidates", "5"], ["--one-per-page"]):
                with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                    run("query", "text", *bad)
