import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from med_evidence import library, multisearch, qa, support
from med_evidence.index import Match


class MultiSearchTests(unittest.TestCase):
    def test_compound_clauses_preserve_negation_numbers_and_order(self):
        question = "哪些图像不能导出？像素间距和尺寸分别是多少？"
        self.assertEqual(multisearch.split(question, 3),
                         ["哪些图像不能导出", "像素间距", "尺寸分别是多少"])
        self.assertEqual(multisearch.split(question, 2), [])
        self.assertEqual(multisearch.split("What is not counted, and which fields use 10 mm?", 3),
                         ["What is not counted", "which fields use 10 mm"])
        self.assertEqual(multisearch.split("In the report, what is missing, and when is it required?", 3),
                         ["In the report, what is missing", "when is it required"])

    def test_ambiguous_or_long_lists_are_not_partially_run(self):
        for question in ("像素间距缺失怎么办？", "图像资料？图像资料？",
                         "图像资料？图像尺寸？处理方式？输出单位？", "What is black and white?"):
            self.assertEqual(multisearch.split(question, 3), [])
        self.assertEqual(multisearch.split("图像资料？图像尺寸？", 1), [])
        self.assertIs(multisearch.routed(qa.search_index, []), qa.search_index)

    def test_interleave_deduplicate_and_respect_page_policy(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE chunks(ref, hash, page)")
        db.executemany("INSERT INTO chunks VALUES (?,?,?)",
                       [("a","doc",1), ("b","doc",1), ("c","other",1), ("d","doc",2)])
        calls = []

        def scoped(conn, query, k):
            self.assertIs(conn, db)
            calls.append(query)
            return [Match(key, 0) for key in {"p": "abd", "q": "bac", "original": "acd"}[query]]

        search = multisearch.routed(scoped, ["p", "q"])
        self.assertEqual([hit.key for hit in search(db, "original", 3)], ["a", "b", "c"])
        self.assertEqual(calls, ["p", "q", "original"])
        scoped.one_per_page = True
        self.assertEqual([hit.key for hit in search(db, "original", 3)], ["a", "c", "d"])

    def test_override_only_when_each_part_has_a_distinct_local_match(self):
        parts = ["alpha beta gamma delta", "epsilon zeta theta"]
        texts = ["alpha beta gamma", "epsilon zeta theta"]
        self.assertTrue(support._parts_supported(parts, texts))
        self.assertFalse(support._parts_supported(parts, ["alpha beta", "gamma delta", texts[1]]))
        self.assertFalse(support._parts_supported(["alpha beta gamma", "alpha beta gamma delta"],
                                                   ["alpha beta gamma delta"]))
        self.assertEqual(support.reason("What is the email address?", [dict(text=t) for t in texts],
                                        parts), "missing_value")

    def test_final_review_cannot_borrow_non_selected_passages(self):
        parts = ["alpha beta gamma delta", "epsilon zeta theta"]
        evidence = [dict(id=1, text="alpha beta gamma delta"), dict(id=2, text="epsilon zeta theta")]
        question = "alpha beta gamma delta; epsilon zeta theta"
        self.assertEqual(qa._validate('{"sources":[2]}', evidence, question, parts=parts)["reason"],
                         "missing_focus")
        self.assertEqual(qa._validate('{"sources":[2,1]}', evidence, question, parts=parts)["status"],
                         "answered")

    def test_topic_only_at_one_end_cannot_override_missing_focus(self):
        for clause in ("visitor parking permit alpha beta gamma delta",
                       "alpha beta gamma delta guest wireless access password"):
            parts = ["pixel size spacing", clause]
            texts = ["pixel size spacing", "alpha beta gamma delta"]
            self.assertFalse(support._parts_supported(parts, texts))

    def test_original_prompt_and_budget_are_preserved(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "db"
        library.sync(path, Path("examples"))
        question = "前景像素数如何计算？像素间距缺失时保留什么？"
        model = Mock(return_value='{"sources":[1,2]}')
        result = qa.ask(path, question, model, decompose=True)
        self.assertEqual(len(result["subqueries"]), 2)
        model.assert_called_once()
        payload = json.loads(model.call_args.args[0][-1]["content"])
        self.assertEqual(payload["question"], question)
        self.assertLessEqual(len(payload["evidence"]), 3)
        self.assertLessEqual(result["evidence_chars"], 1600)
        self.assertNotIn("subqueries", qa.ask(path, question, None))
        small = qa.ask(path, question, model, decompose=True, context_chars=1)
        self.assertEqual(small["reason"], "context_too_small")
        model.assert_called_once()
