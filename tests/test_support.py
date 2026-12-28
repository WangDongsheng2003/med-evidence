import unittest
from unittest.mock import Mock

from med_evidence import qa, support
from med_evidence.qa_evaluation import _score


class EvidenceChecks(unittest.TestCase):
    def test_requested_device_or_location_requires_its_own_value(self):
        for question, unrelated, evidence in [
            ("Which scanner model is listed?", "Camera model: A7", "Scanner model: S-100"),
            ("显示器的型号是什么？", "显示器型号待定", "显示器型号为 Q1"),
            ("Where is the reception desk?", "Support desk in hall B", "Reception desk is on floor 2"),
            ("咨询台在哪？", "咨询台：未知", "咨询台位于二楼")]:
            with self.subTest(question=question):
                self.assertTrue(support.reason(question,[{"text":unrelated}]))
                self.assertIsNone(support.reason(question,[{"text":evidence}]))
        self.assertIsNone(support.reason("Which model was used?",[{"text":"Model A"}]))

    def test_field_name_alone_cannot_answer_value_question(self):
        cases = [
            ("联系邮箱是什么？", "联系邮箱", "team@example.org"),
            ("What is the support telephone number?", "Telephone number", "Tel: +1 555 555 0112"),
            ("指南下载链接", "指南下载链接", "https://example.org/guide"),
            ("活动报名截止日期", "报名截止日期", "2025-03-02"),
            ("What is the file size?", "File size", "2.4 MB"),
        ]
        for question, label, value in cases:
            with self.subTest(label=label):
                self.assertEqual(support.reason(question, [{"text": label + ": ___"}]), "missing_value")
                self.assertIsNone(support.reason(question, [{"text": label + ": " + value}]))

    def test_topic_overlap_does_not_trigger_generation(self):
        evidence = [{"id": 1, "text": "设备测量手册说明，图像尺寸如图。"}]
        generate = Mock(side_effect=AssertionError("no generation expected"))
        result = qa._decide("设备测量手册的访客通行证申领流程是什么？", evidence, 1,
                            generate, ["strict"])["strict"]
        self.assertEqual(result["reason"], "missing_focus")
        self.assertEqual(result["citations"], [])
        generate.assert_not_called()
        self.assertEqual(_score(result, {}, set(), [])["outcome"], "correct_refusal")
        self.assertEqual(_score(result, {}, {"manual.pdf#1"}, [])["outcome"], "false_refusal")

    def test_final_check_uses_only_selected_passages(self):
        evidence = [{"id": 1, "text": "活动通知，截止日期待定。"},
                    {"id": 2, "text": "活动通知，截止日期为 2025年6月1日。"}]
        question = "活动通知的截止日期是什么？"
        for choice, status in [(1, "abstained"), (2, "answered")]:
            generate = Mock(return_value='{"sources":[' + str(choice) + ']}')
            row = qa._decide(question, evidence, 2, generate, ["strict"])["strict"]
            generate.assert_called_once()
            self.assertEqual(row["status"], status)
            if choice == 1:
                self.assertEqual(row["reason"], "missing_value")
                self.assertEqual(row["citations"], [])

    def test_pdf_wrapping_and_followup_words(self):
        text = "像 素 间 距 缺 失 时 不 输 出 平 方 毫 米 面 积。"
        self.assertIsNone(support.reason("像素间距缺失时，这种情况下还能输出平方毫米面积吗？",
                                         [{"text": text}]))
        self.assertIsNone(support.reason("What unit is used for this measurement?", [{"text": "3 mm"}]))
        self.assertEqual(support.reason("Where can I order replacement mounting brackets?",
                                        [{"text": "Image measurements"}]), "missing_focus")
