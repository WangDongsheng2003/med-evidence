"""Verify compound answers without model weights."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from med_evidence import qa, library, experiment
from med_evidence.index import search_index


class PartCheckTests(unittest.TestCase):
    def setUp(self):
        self.parts = ["alpha beta gamma", "delta epsilon zeta", "theta sigma tau"]
        self.q = "; ".join(self.parts)
        self.items = [dict(id=i, text=p, evidence_id=f"ref{i}") for i, p in enumerate(self.parts, 1)]
        self.plan = qa.prepare_parts(None, None, self.parts, self.items, 3, 1600)

    def answer(self, *replies):
        self.model = Mock(side_effect=replies)
        return qa.single(self.q, self.items, len(self.items), self.model, self.parts,
                         focus=True, plan=self.plan)

    def test_only_missing_part_is_reselected_with_original_id(self):
        result = self.answer('{"sources":[2,1]}', '{"sources":[3]}')
        self.assertEqual(result["status"], "answered")
        self.assertEqual([item["id"] for item in result["citations"]], [1,2,3])
        self.assertEqual(self.model.call_count, 2)
        retry = json.loads(self.model.call_args.args[0][-1]["content"])
        self.assertEqual(retry["question"], self.parts[2])
        self.assertEqual(retry["evidence"], [dict(id=3, text=self.parts[2])])
        self.assertEqual([c["retry"] for c in result["part_checks"]], [False, False, True])

    def test_reject_foreign_id_malformed_response_and_refusal(self):
        for retry, reason in [('{"sources":[1]}', "invalid_citation"),
                              ('{"sources":[]}', "partial_evidence"), ('invalid', "invalid_response")]:
            result = self.answer('{"sources":[1,2]}', retry)
            self.assertEqual(result["reason"], reason)
            self.assertEqual(result["citations"], [])
            self.assertNotIn("alpha", result["answer"])
        result = self.answer('{"sources":[]}')
        self.assertEqual(result["reason"], "insufficient_evidence")
        self.model.assert_called_once()

    def test_one_passage_can_support_multiple_parts_without_duplicate_links(self):
        self.items = [dict(self.items[0], text=self.q)]
        self.plan = qa.prepare_parts(None, None, self.parts, self.items, 3, 1600)
        result = self.answer('{"sources":[1]}')
        self.assertEqual([c["source"] for c in result["part_checks"]], [1,1,1])
        self.assertEqual(result["citations"], self.items)
        self.model.assert_called_once()

    def test_missing_part_cannot_borrow_shared_subject(self):
        self.items.pop()
        search = Mock(spec=search_index, return_value=[])
        self.plan = qa.prepare_parts(None, search, self.parts, self.items, 3, 1600)
        search.assert_called_once_with(None, self.parts[2], 6)
        result = self.answer('{"sources":[1,2]}')
        self.assertEqual(result["reason"], "partial_evidence")
        self.assertTrue(result["part_checks"][2]["lookup"])
        self.model.assert_called_once()

    def test_combined_output_must_fit_existing_budget(self):
        self.plan["budget"] = 20
        result = self.answer('{"sources":[1,2,3]}')
        self.assertEqual(result["reason"], "context_too_small")
        self.assertFalse(result["citations"])

    def test_lookup_stays_in_snapshot_and_reuses_id(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "db"
        library.sync(path, Path("examples"))
        parts = ["100 px 换算示例", "像素间距缺失时保留什么"]
        with library._snapshot(path) as conn:
            first, _ = qa._context(conn, parts[0], search_index, 1, 1600)
            search = Mock(wraps=search_index)
            search.candidates = 3
            plan = qa.prepare_parts(conn, search, parts, first, 3, 1600)
            search.assert_called_once_with(conn, parts[1], 3)
        best = plan["groups"][1][0]
        self.assertEqual(best["page"], 2)
        model = Mock(side_effect=['{"sources":[1]}', json.dumps({"sources":[best["id"]]})])
        result = qa.single("？".join(parts), first, 1, model, parts, plan=plan)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(len(result["citations"]), 2)

    def test_measured_usage_includes_all_model_calls(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = root / "db"
        library.sync(db, Path("examples"))
        data = json.loads(Path("examples/evaluation.json").read_text(encoding="utf-8"))
        data["cases"] = [dict(query="100 px 换算示例？像素间距缺失时保留什么？",
                              relevant={"manual.pdf": [1, 2]})]
        dataset = root / "test.json"
        dataset.write_text(json.dumps(data))

        class Model:
            def __call__(self, messages):
                self.last_usage = dict(prompt_tokens=7, completion_tokens=3)
                item = json.loads(messages[-1]["content"])["evidence"][0]
                return json.dumps(dict(sources=[item["id"]]))

        methods = {"BM25": search_index, "RRF": search_index}
        report = experiment.compare(db, dataset, methods, Model(), 3, verify_parts=True)
        for score in report["cases"][0]["scores"].values():
            self.assertEqual(score["model_calls"], 2)
            self.assertEqual(score["usage"], dict(prompt_tokens=14, completion_tokens=6))
            self.assertTrue(score["full_coverage"])
