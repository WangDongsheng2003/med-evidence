"""Contrast cases for requests that share document terms but ask for different facts."""
import unittest
from unittest.mock import Mock

from med_evidence import qa, support
from med_evidence.qa_evaluation import _score


class RequestedDetailTests(unittest.TestCase):
    def test_label_and_its_value_must_be_together(self):
        pairs = [
            ("Which font family is required to edit the reporting template?",
             "Reporting template in a red font. Font family: ___", "Font family: Arial"),
            ("What is the room number for the annual training workshop?",
             "Annual training workshop. Room number: TBD. Number of seats: 50.", "Room B-205"),
            ("Which project code is required for registration?",
             "Registration project code: unknown.", "Project code: XZ-15"),
            ("报告的工单编号是什么？", "工单编号：待定。其他编号：123。", "工单编号为 AB-12"),
            ("培训的房间号是多少？", "培训房间号：___", "房间号：２０６"),
        ]
        for question, blank, filled in pairs:
            with self.subTest(question=question):
                self.assertEqual(support.reason(question, [{"text": blank}]), "missing_attribute")
                self.assertIsNone(support.reason(question, [{"text": blank + "\n" + filled}]))
        self.assertEqual(support.reason("What is the project code?",
                                        [{"text": "Project code:"}, {"text": "XZ-15"}]),
                         "missing_attribute")
        self.assertEqual(support.reason("Which font family is required?",
                                        [{"text": "Font family is required."}]), "missing_attribute")

    def test_actor_requires_an_action_and_its_object(self):
        question = "Who designed the corporate logo on the worksheet?"
        for text in ("Corporate logo on worksheet. Kim designed the chart.",
                     "Corporate logo on worksheet. Designed by Kim.",
                     "The worksheet logo was designed by unknown.", "Nobody designed the logo.",
                     question):
            self.assertEqual(support.reason(question, [{"text": text}]), "missing_relation")
        for text in ("Kim designed the corporate logo on the worksheet.",
                     "The corporate logo on the worksheet is blue. The logo was designed by Kim."):
            self.assertIsNone(support.reason(question, [{"text": text}]))
        self.assertIsNone(support.reason("Who approved the protocol?", [{"text": "Lee approved the protocol."}]))
        self.assertEqual(support.reason("报告由谁审核？", [{"text": "报告由谁审核尚未确定。"}]), "missing_relation")
        self.assertIsNone(support.reason("报告由谁审核？", [{"text": "报告由张三审核。"}]))
        self.assertIsNone(support.reason("报告是由谁审核的？", [{"text": "报告由张三审核。"}]))

    def test_counts_and_existing_phone_format_are_not_identifiers(self):
        self.assertIsNone(support.reason("What is the total number of reports?",
                                         [{"text": "Total number of reports is 15."}]))
        self.assertIsNone(support.reason("What is the telephone number?", [{"text": "Tel: +1 555 555 0112"}]))

    def test_mixed_question_rejected_without_generation(self):
        for clause, reason in [("Which project code is required for registration?", "missing_attribute"),
                               ("Who approved the training protocol?", "missing_relation")]:
            model = Mock()
            parts = ["What is the training date?", clause]
            evidence = [dict(id=1, text="Training date is June 1. Registration for the training protocol.")]
            result = qa.single(" ".join(parts), evidence, 1, model, parts)
            self.assertEqual(result["reason"], reason)
            self.assertFalse(result["citations"])
            model.assert_not_called()
            self.assertEqual(_score(result, {}, set(), [])["outcome"], "correct_refusal")
            self.assertEqual(_score(result, {}, {"manual.pdf#1"}, [])["outcome"], "false_refusal")

    def test_final_review_does_not_borrow_from_unselected_evidence(self):
        question = "Who approved the training protocol?"
        evidence = [dict(id=1, text="The training protocol was approved."),
                    dict(id=2, text="Lee approved the training protocol.")]
        model = Mock(return_value='{"sources":[1]}')
        result = qa.single(question, evidence, 2, model, [])
        self.assertEqual(result["reason"], "missing_relation")
        self.assertFalse(result["citations"])
        model.assert_called_once()

    def test_only_a_verified_supplement_can_fill_a_missing_field(self):
        parts = ["What is the training date?", "What is the room number for training?"]
        initial = dict(id=1, text="Training date is June 1. The training room is nearby.")
        extra = dict(id=2, text="Training room number: B12.")
        groups = qa._part_options(parts, [initial, extra])
        self.assertEqual(groups[1], [extra])
        plan = dict(groups=groups, looked_up=[1], budget=1600)
        for reply, status in [('{"sources":[2]}', "answered"), ('{"sources":[]}', "abstained")]:
            model = Mock(side_effect=['{"sources":[1]}', reply])
            result = qa.single(" ".join(parts), [initial], 1, model, parts, plan=plan)
            self.assertEqual(result["status"], status)
            self.assertEqual(model.call_count, 2)
            self.assertEqual(result["citations"], [initial, extra] if status == "answered" else [])
