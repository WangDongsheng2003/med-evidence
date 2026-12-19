"""Question splits are manual labels, independent of predictions."""
import hashlib
import json
import unittest

from med_evidence import holdout


class HoldoutTests(unittest.TestCase):
    def setUp(self):
        self.old = [{"cases": [dict(query="Old term?", phrases=["Prior answer"])]}]
        self.positive = dict(query="What changed?", group="holdout", relevant={"a": [1]},
                             phrases=["detail"], anchors={"a#1": "detail"})
        self.negative = dict(query="Any other changes?", group="holdout", relevant={}, phrases=[])
        self.data = dict(documents={"a": "original"}, cases=[self.positive, self.negative])

    def raw(self):
        return json.dumps(self.data).encode()

    def report(self):
        return dict(dataset=hashlib.sha256(self.raw()).hexdigest(), documents=self.data["documents"],
                    cases=[dict(self.positive, relevant=["a#1"]), dict(self.negative, relevant=[])])

    def test_manual_partial_label_survives_a_failed_split(self):
        report = self.report()
        report["cases"][1].update(subqueries=[], scores={"BM25": {"outcome": "false_answer"}})
        labeled = holdout.attach(self.raw(), self.old, [2], report)
        self.assertEqual([r["validation_group"] for r in labeled["cases"]], ["single", "mixed"])
        self.assertNotIn("validation_group", report["cases"][1])
        self.assertEqual(holdout.check(self.raw(), self.old, [])[1][1][0], "unknown")

    def test_normalized_duplicates_within_and_across_datasets(self):
        for q in ["Ｏｌｄ TERM！", "what-changed"]:
            self.negative["query"] = q
            with self.assertRaises(ValueError):
                holdout.check(self.raw(), self.old, [])

    def test_historical_excerpts_and_partial_labels_are_checked(self):
        for ids in [[0], [3], [1], [2, 2]]:
            with self.assertRaises(ValueError):
                holdout.check(self.raw(), self.old, ids)
        self.positive["anchors"]["a#1"] = "prior-answer."
        with self.assertRaises(ValueError):
            holdout.check(self.raw(), self.old, [])

    def test_require_an_anchor_per_page(self):
        self.positive["relevant"]["a"].append(2)
        with self.assertRaises(ValueError):
            holdout.check(self.raw(), self.old, [])
        self.positive["anchors"]["a#2"] = "more details"
        self.assertEqual(holdout.check(self.raw(), self.old, [])[1][0][0], "multi")

    def test_report_hash_order_and_labels_must_agree(self):
        for change in [dict(dataset="changed"), dict(documents={}), dict(cases=[])]:
            with self.assertRaises(ValueError):
                holdout.attach(self.raw(), self.old, [], dict(self.report(), **change))
        for change in [dict(query="different"), dict(anchors={}), dict(phrases=[]), dict(relevant=[])]:
            report = self.report()
            report["cases"][0].update(change)
            with self.assertRaises(ValueError):
                holdout.attach(self.raw(), self.old, [], report)
