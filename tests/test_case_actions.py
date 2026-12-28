"""Exercise the local tool protocol with synthetic text only."""
from threading import Event
import unittest
from unittest.mock import patch

try:
    from med_evidence import assistant, case_actions, mdt
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None, "requires API dependencies")
class CaseActions(unittest.TestCase):
    def setUp(self):
        self.data = dict(question="请核对标本号、日期和测量尺寸", team=["clinical","pathology","ultrasound","qc"],
            sources=[
                dict(role="pathology",tool="note",text="标本号 S01，接收日期 2026-01-09。"),
                dict(role="clinical",tool="note",text="合成备注。标本号 S01，取材日期 2026-01-08。"),
                dict(role="ultrasound",tool="note",text="模拟甲状腺超声，左叶结节约 1.2 × 0.8 cm。"),
                dict(role="ultrasound",tool="measure",text="长径 45 px。")])
        self.events = []

    def consult(self, dispatcher=None, **kwargs):
        body = mdt.Consultation(**{**self.data,**kwargs})
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            return mdt.conference(body,self.events.append,Event(),None,dispatcher=dispatcher)

    def test_native_choice_consumes_results_and_does_not_skip_requested_tools(self):
        requests = []
        def exchange(path,payload,timeout):
            requests.append(payload)
            name = ("timeline","measurements")[len(requests)-1]
            return dict(choices=[dict(finish_reason="tool_calls",message=dict(tool_calls=[assistant._call(name,0)]))])
        with patch.object(assistant.vision,"_exchange",side_effect=exchange):
            result = self.consult(case_actions.next_tool)
        self.assertEqual([a["key"] for a in result["plan"]["actions"]],["timeline","measurements","linkage"])
        options = [{s["function"]["name"] for s in p["tools"]} for p in requests]
        self.assertEqual(options,[{"timeline","linkage","measurements"},{"measurements","linkage"}])
        observation = requests[1]["messages"][-1]
        self.assertEqual(observation["role"],"tool")
        self.assertIn("完成",observation["content"])
        self.assertNotIn("合成备注",str(requests))
        self.assertNotIn("S01",str(requests))
        lines = result["assessment"]["lines"]
        self.assertEqual([line["refs"] for line in lines if line["text"].startswith("2026")],[["E2.1"],["E1.1"]])
        proof = {r["id"] for r in result["evidence"]}
        self.assertTrue(all(set(line["refs"])<=proof for line in lines))
        for value in ["综合报告","12 × 8 mm","45 px","不可与报告毫米值作差","标本号记录相同"]:
            self.assertIn(value,result["report"])
        self.assertFalse(result["blocked"])

    def test_invalid_model_arguments_cannot_authorize_another_tool(self):
        call = assistant._call("timeline",0)
        call["function"]["arguments"] = '{"file":"other"}'
        response = dict(choices=[dict(finish_reason="tool_calls",message=dict(tool_calls=[call]))])
        with patch.object(assistant.vision,"_exchange",return_value=response):
            result = self.consult(case_actions.next_tool)
        actions = result["plan"]["actions"]
        self.assertEqual(actions[0]["via"],"规则回退")
        self.assertEqual({a["key"] for a in actions},{"timeline","measurements","linkage"})

    def test_partial_result_rechecks_only_the_affected_specialty(self):
        result = self.consult(unavailable=[dict(role="clinical",tool="document")])
        self.assertTrue(result["blocked"])
        actions = result["plan"]["actions"]
        self.assertEqual(actions[0]["via"],"重新规划")
        self.assertEqual(actions[0]["key"],"find_text")
        self.assertEqual(actions[0]["count"],1)
        self.assertEqual(len(actions),4)
        lines = result["assessment"]["lines"]
        self.assertEqual([r["refs"] for r in lines if "原文　" in r["text"]],[["E2.1"]])
        self.assertIn("45 px",result["report"])
        self.assertIn("文档摘录未完成",result["report"])
        self.assertTrue(any("PDF" in a for a in result["assessment"]["actions"]))

    def test_replan_retrieves_an_unselected_excerpt_without_exposing_the_full_document(self):
        report = "所见待审。" + ("普通记录。" * 48) + "原始记录 13 mm。无关原文。"
        result = self.consult(question="检查所见",sources=[dict(role="ultrasound",tool="document",text=report)],
                              unavailable=[dict(role="ultrasound",tool="measure")])
        line = next(r for r in result["assessment"]["lines"] if "原始记录 13 mm" in r["text"])
        role = next(r for r in result["roles"] if r["role"]=="ultrasound")
        self.assertNotIn(line["refs"][0],role["refs"])
        self.assertIn(line["refs"][0],{r["id"] for r in result["evidence"]})
        self.assertNotIn("无关原文",str(result))
        self.assertTrue(result["blocked"])

    def test_failed_and_empty_are_distinct_and_replanned_once(self):
        sources = [dict(role="clinical",tool="note",text="合成主诉，未提供日期。")]
        for invalid in (False,True):
            with self.subTest(invalid=invalid), patch.object(case_actions,"timeline",return_value=(
                    [dict(text="越界内容",refs=["E8.8"])] if invalid else [])):
                result = self.consult(sources=sources,question="整理时间线")
            actions = result["plan"]["actions"]
            self.assertEqual([a["key"] for a in actions],["timeline","find_text"])
            self.assertEqual(actions[0]["state"],"失败" if invalid else "没有命中")
            self.assertEqual(actions[1]["via"],"重新规划")
            self.assertNotIn("越界内容",result["report"])
            self.assertEqual(result["blocked"],invalid)
            self.assertIn("整理时间线失败" if invalid else "未提取到有效日期",result["report"])

    def test_model_can_stop_only_after_sufficient_evidence(self):
        def decide(q,p,options,history):
            return ("finish" if history else "measurements"),"本机模型"
        result = self.consult(decide,question="核对测量大小")
        self.assertEqual([r["key"] for r in result["plan"]["actions"]],["measurements","finish"])
        result = self.consult(decide)
        self.assertNotIn("finish",[r["key"] for r in result["plan"]["actions"]])

    def test_failure_scope_and_stop(self):
        for role,tool in [("qc","document"),("radiology","document"),("clinical","slide"),
                          ("pathology","histology"),("ultrasound","measure")]:
            with self.assertRaises(ValueError):
                self.consult(unavailable=[dict(role=role,tool=tool)])
        def cancel(*args):
            raise InterruptedError
        with self.assertRaises(InterruptedError):
            self.consult(cancel)

    def test_ct_only_has_no_cross_report_size_task(self):
        body = mdt.Consultation(question="分割 CT 解剖结构",team=["radiology","qc"],sources=[],
                                imaging=dict(mode="anatomy",token="b"*48,confirmed=True))
        def decide(prompt,data,choices):
            self.assertEqual(set(choices),{"overview","imaging"})
            return "imaging"
        names = {k:mdt.DEPARTMENTS[k][0] for k in body.team}
        plan = mdt.case_plan.build(body,names,decide)
        self.assertEqual(plan["via"],"本机模型")
        self.assertEqual(plan["key"],"imaging")
