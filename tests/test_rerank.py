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
from med_evidence.hybrid import HybridSearch
from med_evidence.inference import LocalReranker
from med_evidence.vectors import VectorSearch, embed

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ModelTests(unittest.TestCase):
    def test_accept_single_logit_only(self):
        scorer = LocalReranker.__new__(LocalReranker)
        for shape, value in [((1, 1), -3.5), ((1,), 0.0), ((1, 2), 1.0),
                             ((1, 1, 512), 1.0), ((1,), float("inf")), ((1,), float("nan"))]:
            output = Mock(shape=shape)
            output.item.return_value = value
            scorer._predict = Mock(return_value=(output, 5))
            if shape in ((1, 1), (1,)) and value in (-3.5, 0.0):
                self.assertEqual(scorer.score("问题", "候选"), value)
            else:
                with self.assertRaises(ValueError):
                    scorer.score("问题", "候选")
            scorer._predict.assert_called_once_with("问题", "候选")

    def test_pair_token_limit_and_missing_files(self):
        scorer = LocalReranker.__new__(LocalReranker)
        scorer.tokenizer = Mock()
        scorer.tokenizer.encode.return_value.ids = [0] * 513
        with self.assertRaisesRegex(ValueError, "512"):
            scorer.score("长问题", "长文本")
        scorer.tokenizer.encode.assert_called_once_with("长问题", "长文本")
        with self.assertRaisesRegex(ValueError, "model.onnx"):
            LocalReranker(EXAMPLES)


class RerankTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "index.db"
        library.sync(self.db, EXAMPLES)
        self.encoder = Mock(key="vectors")
        self.encoder.encode.return_value = [1, 0]
        embed(self.db, self.encoder)
        self.vector = VectorSearch(self.encoder, min_score=0.5)
        self.scorer = Mock(key="pairs")
        self.scorer.score.side_effect = lambda q, text: 2.0 if "掩膜" in text else -1.0

    def query(self, query="尺寸", k=3, **options):
        search = HybridSearch(self.vector, reranker=self.scorer, **options)
        return library.query(self.db, query, k, search=search)["hits"]

    def test_rerank_before_k_and_trace_original_ranks(self):
        text = "测量输出字段"
        prior = library.query(self.db, text, 3, search=HybridSearch(self.vector))["hits"]
        self.assertEqual(prior[0]["page"], 1)
        best, = self.query(text, 1)
        self.assertEqual((best["page"], best["score"]), (3, 2))
        original = prior[best["rrf_rank"] - 1]
        self.assertEqual(best["rrf_score"], original["score"])
        for field in ("evidence_id", "vector_rank", "bm25_rank"):
            self.assertEqual(best[field], original[field])
        # One call per unique candidate, including the part beyond the preview.
        self.assertEqual(self.scorer.score.call_count, len(prior))
        for hit, call in zip(prior, self.scorer.score.call_args_list):
            full = library.show(self.db, hit["evidence_id"])["text"]
            self.assertEqual(call.args, (text, full))
        self.assertTrue(any(len(c.args[1]) > 160 for c in self.scorer.score.call_args_list))

    def test_ties_keep_rrf_order_and_pool_is_bounded(self):
        self.scorer.score.side_effect = None
        self.scorer.score.return_value = -0.4
        hits = self.query("不存在的词语", 2, candidates=2)
        self.assertEqual([hit["rrf_rank"] for hit in hits], [1, 2])
        self.assertEqual(self.scorer.score.call_count, 2)

    def test_empty_pool_skips_model(self):
        self.encoder.encode.return_value = [-1, 0]
        self.assertEqual(self.query("费用报销"), [])
        self.scorer.score.assert_not_called()

    def test_select_best_chunk_per_page_after_scoring(self):
        library.sync(self.db, EXAMPLES, chunk_size=60, overlap=10)
        embed(self.db, self.encoder)
        self.scorer.score.side_effect = lambda q, text: 1.0 if "平方毫米" in text else 0.0
        hits = self.query("费用报销", 3, candidates=20, one_per_page=True)
        self.assertEqual(len({hit["page"] for hit in hits}), 3)
        self.assertIn("平方毫米", hits[0]["snippet"])

    def test_errors_propagate_and_original_search_still_works(self):
        self.scorer.score.side_effect = ValueError("推理失败")
        with self.assertRaisesRegex(ValueError, "推理失败"):
            self.query()
        self.assertTrue(library.query(self.db, "尺寸", search=HybridSearch(self.vector))["hits"])

    def test_query_matches_evaluation(self):
        search = HybridSearch(self.vector, reranker=self.scorer, one_per_page=True)
        report = evaluate(self.db, EXAMPLES / "evaluation.json", 3, search=search)
        for case in report["cases"]:
            hits = self.query(case["query"], one_per_page=True)
            self.assertEqual(case["ranked"], [f"manual.pdf#{h['page']}" for h in hits])

    def test_cli_routes_and_invalid_combination(self):
        def run(*args):
            output = StringIO()
            with patch("sys.argv", ["med_evidence", *args, "--db", str(self.db)]), redirect_stdout(output):
                main()
            return json.loads(output.getvalue())

        with patch("med_evidence.__main__.LocalEncoder", return_value=self.encoder), \
             patch("med_evidence.__main__.LocalReranker", return_value=self.scorer):
            options = ["--model-dir", "encoder", "--hybrid", "--rerank-dir", "reranker"]
            result = run("query", "尺寸", *options)
            report = run("evaluate", str(EXAMPLES / "evaluation.json"), *options)
            for item in (result, report):
                self.assertEqual(item["method"], "rrf+rerank")
                self.assertEqual(item["reranker"], self.scorer.key)
            self.assertIn("rrf_rank", result["hits"][0])
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                run("query", "尺寸", "--rerank-dir", "reranker")
