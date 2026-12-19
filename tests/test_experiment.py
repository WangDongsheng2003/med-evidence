from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from med_evidence import evaluation, experiment, library, qa
from med_evidence.index import search_index


class ExperimentTests(unittest.TestCase):
    def test_anchor_needs_correct_document_page_and_unsplit_text(self):
        labels = {"a#1": "first line", "b#1": "second line"}
        chunks = [dict(sha256="a", page=1, text="first\nline second line"),
                  dict(sha256="b", page=1, text="second"),
                  dict(sha256="b", page=1, text="line"),
                  dict(sha256="b", page=2, text="second line")]
        result = experiment._coverage(chunks, {"a": "a", "b": "b"}, labels)
        self.assertEqual(result["pages"], ["a#1", "b#1", "b#2"])
        self.assertEqual(result["matched"], ["a#1"])

    def test_same_selection_is_scored_three_ways_without_leaking_anchors(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = root / "index.db"
        library.sync(db, Path("examples"))
        source = json.loads(Path("examples/evaluation.json").read_text(encoding="utf-8"))
        case = source["cases"][6]
        source["cases"] = [case]
        case["group"] = "double"
        case["anchors"] = dict(zip(["manual.pdf#1", "manual.pdf#2"], case["phrases"]))
        path = root / "set.json"
        path.write_text(json.dumps(source))
        model = Mock(return_value='{"sources":[1,2]}')
        methods = {"BM25": search_index, "RRF": search_index}
        report = experiment.compare(db, path, methods, model, 2)
        self.assertEqual(model.call_count, 2)
        payload = json.loads(model.call_args.args[0][-1]["content"])
        self.assertEqual(set(payload), {"question", "evidence"})
        scores = report["cases"][0]["scores"]["BM25"]["coverage"]
        self.assertEqual(len(scores["first"]["matched"]), 1)
        self.assertEqual(len(scores["selected"]["matched"]), 2)
        self.assertEqual(scores["selected"], scores["primary"])
        for invalid in ({"manual.pdf#1": "x"}, dict.fromkeys(case["anchors"], "nonexistent")):
            case["anchors"] = invalid
            path.write_text(json.dumps(source))
            with self.assertRaises(ValueError):
                experiment.compare(db, path, methods, model, 2)
        self.assertEqual(model.call_count, 2)

    def test_same_retrieval_is_reused_and_errors_stay_in_denominator(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = root / "study.sqlite3"
        library.sync(db, Path("examples"))
        source = json.loads(Path("examples/evaluation.json").read_text(encoding="utf-8"))
        source["cases"] = [source["cases"][0], dict(query="xyz987654", relevant={})]
        source["cases"][0]["group"] = "holdout"
        dataset = root / "dataset.json"
        dataset.write_text(json.dumps(source))
        calls = []

        def search(conn, question, k):
            calls.append(question)
            return search_index(conn, question, k)

        class Model:
            def __call__(self, messages):
                self.last_usage = dict(prompt_tokens=10, completion_tokens=1)
                raise qa.OutputLimit()

        report = experiment.compare(db, dataset, {"BM25": search, "RRF": search}, Model(), 3)
        self.assertEqual(len(calls), 4)
        self.assertEqual(report["local"]["BM25"]["errors"], 1)
        self.assertEqual(report["cases"][0]["scores"]["BM25"]["reason"], "output_limit")
        self.assertEqual(report["local"]["RRF"]["correct_refusals"], 1)
        self.assertEqual(report["local"]["BM25"]["total_tokens"], 11)
        self.assertEqual(report["local"]["BM25"]["skipped_model"], 1)
        self.assertEqual(report["cases"][0]["group"], "holdout")
        self.assertTrue(report["cases"][0]["scores"]["BM25"]["model_called"])
        self.assertFalse(report["cases"][1]["scores"]["RRF"]["model_called"])
        self.assertEqual(report["local"]["BM25"]["full_coverage_rate"], 0)
        path = root / "report.json"
        path.write_text(json.dumps(report))
        self.assertEqual(evaluation.load_report(db, path)["cases"], report["cases"])

    def test_baseline_matches_labels_groups_and_ranked_pages(self):
        score = dict(outcome="error", usage={"completion_tokens": 128}, evidence_ids=["unused"])
        case = dict(group="holdout", query="q", relevant=["p"], phrases=["word"],
                    ranked={"BM25": ["p"]}, scores={"BM25": score})
        report = dict(version=1, k=3, documents={}, settings={}, cases=[case])
        old = deepcopy(report)
        result = experiment.with_baseline(report, old)
        self.assertNotIn("baseline", case)
        self.assertEqual(result["cases"][0]["baseline"]["BM25"],
                         dict(outcome="error", completion_tokens=128))
        for field in ("query", "relevant", "phrases", "group", "ranked"):
            changed = deepcopy(old)
            changed["cases"][0][field] = None
            with self.assertRaisesRegex(ValueError, "第 1 题"):
                experiment.with_baseline(report, changed)
        with self.assertRaises(ValueError):
            experiment.with_baseline(report, dict(old, k=2))
