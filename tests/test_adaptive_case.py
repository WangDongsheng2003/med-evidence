"""Integration checks for bounded planning, replanning and cited answers."""
from threading import Event
import unittest
from unittest.mock import patch

try:
    from med_evidence import case_actions, case_agent, case_plan, mdt
except ImportError:
    mdt = None


def note(role, text, tool="note"):
    return dict(role=role, text=text, tool=tool)


GAP = "请核对标本号，计算取材到接收相隔几天。"
SPECIMEN = [note("clinical","标本号 S01，取材日期 2026-02-28。"),
            note("pathology","标本号 S01，接收日期 2026-03-02。")]
SIZE = "只核对报告尺寸和单位，不要整理时间线。"


@unittest.skipIf(mdt is None, "requires API dependencies")
class AdaptiveCase(unittest.TestCase):
    def run_case(self, question, sources, dispatcher=None, **kwargs):
        body = mdt.Consultation(question=question, team=list(mdt.DEPARTMENTS),
                                automatic=True, sources=sources, **kwargs)
        self.events = []
        with patch.object(mdt, "local_choice", side_effect=lambda p,d,c:c[0]):
            self.data = mdt.conference(body,self.events.append,Event(),None,dispatcher=dispatcher)
        self.plan = self.data["plan"]
        self.actions = self.plan["actions"]
        self.keys = [a["key"] for a in self.actions]
        self.assertEqual(len(self.keys),len(set(self.keys)))
        proof = {row["id"] for row in self.data["evidence"]}
        lines = self.data["assessment"]["answer"]["lines"]
        self.assertTrue(1 <= len(lines) <= 4)
        self.assertTrue(all(set(row["refs"]) <= proof for row in lines))
        self.reply = "\n".join(row["text"] for row in lines)

    def follow(self, question):
        body = case_agent.Follow(snapshot="a"*48,question=question)
        names = {k:v[0] for k,v in mdt.DEPARTMENTS.items()}
        return case_agent.follow(self.data,body,names,None)

    def test_calendar_gap_requires_two_observations_even_if_model_stops_early(self):
        self.run_case(GAP,SPECIMEN,dispatcher=lambda *args:("finish","本机模型"))
        self.assertNotIn("interval",self.plan["initial"])
        self.assertEqual(set(self.keys[:2]),{"linkage","timeline"})
        self.assertEqual(self.keys[2:],["interval"])
        self.assertEqual(self.actions[0]["via"],"规则回退")
        self.assertIn("计算取材至接收间隔",self.actions[1]["added"])
        self.assertIn("相隔 2 天",self.reply)
        self.assertEqual(len(self.data["assessment"]["answer"]["lines"][0]["refs"]),2)
        self.assertFalse(self.data["blocked"])
        reason = self.follow("为什么选择这些工具？")
        self.assertEqual(reason["focus"],"strategy")
        self.assertIn("据此追加",str(reason["lines"]))
        self.assertIn("相隔 2 天",str(self.follow("取材到接收相隔几天？")["lines"]))
        self.assertNotIn("相隔 2 天",str(self.follow("住院几天？")["lines"]))

    def test_conflict_or_unlinked_dates_do_not_support_a_gap(self):
        for text in ("标本号 S02，接收日期 2026-03-02。","接收日期 2026-03-02。",
                     "标本号 S01，接收日期 2026-02-27。","标本号 S01，未提供接收日期。"):
            with self.subTest(text=text):
                self.run_case(GAP,[SPECIMEN[0],note("pathology",text)])
                self.assertNotIn("interval",self.keys)
                self.assertNotRegex(self.reply,r"相隔 \d+ 天")
                self.assertIn("暂不计算间隔",self.reply)
                self.assertNotIn("相隔 2 天",str(self.follow(GAP)["lines"]))
                if "S02" in text:
                    self.assertTrue(self.data["blocked"])

    def test_dispatch_date_is_never_replaced_by_collection_date(self):
        self.run_case("送检到接收相隔几天？",SPECIMEN)
        self.assertNotIn("interval",self.keys)
        self.assertIn("只计算取材至接收",self.reply)
        self.assertNotIn("相隔 2 天",str(self.follow("取材到送检间隔几天？")["lines"]))

    def test_no_dates_no_calculation_explains_missing_prerequisites(self):
        self.run_case(GAP,[note("clinical","模拟送检单，未提供取材时间。")])
        self.assertNotIn("interval",self.keys)
        self.assertEqual(self.keys.count("find_text"),1)
        self.assertIn("计算取材至接收间隔",self.plan["remaining"])
        self.assertIn("缺少前置结果",str(self.follow("为什么跳过计算间隔？")["lines"]))

    def test_raw_sentence_then_unit_check_no_unrequested_dates(self):
        self.run_case(SIZE,[note("radiology","模拟影像所见，检查日期 2026-03-04，原文范围约为 12 × 7 mm，请复核。"),
                            note("clinical","历史记录 33 × 44 mm。")])
        self.assertEqual(self.keys,["measurements","raw_sizes","units"])
        self.assertEqual(self.actions[0]["state"],"没有命中")
        self.assertEqual(self.actions[1]["via"],"重新规划")
        self.assertIn("对象待核",self.reply)
        self.assertIn("12 × 7 mm",self.reply)
        self.assertNotIn("33 × 44 mm",self.reply)
        self.assertFalse(self.data["blocked"])

    def test_internal_tool_failure_keeps_quoted_evidence_but_blocks_export(self):
        with patch.object(case_actions,"measurements",side_effect=RuntimeError("private error")):
            self.run_case(SIZE,[note("ultrasound","模拟超声，左叶结节约 1.2 × 0.8 cm。")])
        self.assertTrue(self.data["blocked"])
        self.assertEqual(self.actions[0]["state"],"失败")
        self.assertIn("失败",self.reply)
        self.assertIn("1.2 × 0.8 cm",self.reply)
        self.assertNotIn("private error",str(self.data))

    def test_pixels_never_converted_to_mm(self):
        self.run_case("只核对尺寸，像素能换算为毫米吗？",[note("ultrasound","长径 45 px。","measure")])
        self.assertEqual(self.keys,["measurements","units"])
        self.assertIn("不能直接换算",self.reply)
        self.assertIn("45 px",self.reply)
        self.assertNotIn("45 mm",self.reply)

    def test_labs_with_units_are_not_image_measurements(self):
        self.run_case("只核对 TSH 检验结果及单位。",[note("clinical","检验日期 2026-03-01，TSH 2.5 mIU/L，CRP 3 mg/L。")])
        self.assertEqual(self.keys,["labs"])
        self.assertIn("2.5 mIU/L",self.reply)
        self.assertNotIn("CRP",self.reply)
        self.assertEqual(case_plan.objectives("只整理时间线，不要看 TSH。")["requested"],["timeline"])

    def test_slide_inference_failure_uses_only_existing_same_role_quality(self):
        tiles = ["a"*mdt.histology.ENCODED,"b"*mdt.histology.ENCODED]
        plan = dict(confirmed_he=True,width=400,height=400,separate_blocks=True,anchor=0,tiles=tiles)
        with patch.object(mdt.histology,"consult",side_effect=mdt.histology.Problem("未完成")) as model:
            self.run_case("核对病理视野",[note("pathology","已检查图块尺寸。","slide"),
                                         note("clinical","临床主诉，模拟资料。")],histology=plan)
        model.assert_called_once()
        self.assertTrue(self.data["blocked"])
        self.assertIn("quality",self.keys)
        self.assertNotIn("find_text",self.keys)
        self.assertEqual(self.actions[0]["refs"],["E1.1"])
        self.assertIn("没有完成",self.reply)
        self.assertIn("已有质量记录",self.data["report"])

    def test_interruption_does_not_start_recovery(self):
        with patch.object(case_actions,"measurements",side_effect=InterruptedError), \
             patch.object(case_actions.case_metrics,"reported_dimensions") as lookup:
            with self.assertRaises(InterruptedError):
                self.run_case(SIZE,[note("radiology","模拟范围 12 × 7 mm。")])
        lookup.assert_not_called()
