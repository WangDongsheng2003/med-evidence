from threading import Event
import unittest
from unittest.mock import patch

try:
    from med_evidence import agent_benchmark, case_agent, case_audit, case_archive, knowledge_scope, mdt
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None, "requires api extras")
class EvidenceTests(unittest.TestCase):
    def consult(self, *records, question="请核对取材到接收相隔几天"):
        body = mdt.Consultation(team=list(mdt.DEPARTMENTS), automatic=True, question=question,
            sources=[dict(role=k, tool="document", text=text, item=i)
                     for i,(k,text) in enumerate(records,1)])
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            return mdt.conference(body,lambda _:None,Event(),None,parallel=True)

    def test_event_status_applies_to_timeline_answer_and_followup(self):
        for phrase in ("计划取材日期 2026-01-01，实际未取材", "拟取材日期 2026-01-01",
                       "取材日期 2026-01-01（已取消）", "取材日期 2026-01-01，待确认",
                       "取材日期 2026-01-01。实际未取材","计划取材，取材日期 2026-01-01","实际未取材"):
            with self.subTest(phrase=phrase):
                result = self.consult(("clinical","模拟临床记录，标本号 S01。"+phrase+"。"),
                                      ("pathology","模拟病理登记。标本号 S01，接收日期 2026-01-03。"))
                self.assertTrue(result["blocked"])
                self.assertNotIn("2026-01-01",str(result["case"]["timeline"]))
                self.assertNotIn("相隔 2 天",result["report"])
                self.assertTrue(result["assessment"]["questions"])
                follow = case_agent.follow(result,case_agent.Follow(snapshot="a"*48,question="取材到接收相隔几天？"),
                                           {k:v[0] for k,v in mdt.DEPARTMENTS.items()},None)
                self.assertNotIn("相隔 2 天",str(follow))

    def test_same_original_is_not_independent(self):
        record = "模拟送检单。标本号 S01，目标编号 A1，取材日期 2026-01-08。"
        result = self.consult(("clinical",record),("pathology",record.replace(" ","\n").replace("，",",")))
        self.assertTrue(result["blocked"])
        self.assertNotIn("记录相同", result["report"])
        self.assertEqual(result["assessment"]["fusion"][0]["status"],"review")
        self.assertIn("同源",result["summary"])
        self.assertEqual(len(result["case"]["timeline"]),1)

    def test_case_id_conflict_takes_precedence_over_shared_target(self):
        result = self.consult(("radiology","病例号 C1，目标号 T1。"),("ultrasound","病例号 C2，目标号 T1。"))
        self.assertTrue(result["blocked"])
        self.assertEqual(result["assessment"]["fusion"][0]["status"],"conflict")
        self.assertEqual({r["target"] for r in result["plan"]["handoffs"]},{"radiology","ultrasound"})
        self.assertIn("病例号待核对",result["summary"])

    def test_cannot_fabricate_a_claim_with_a_valid_ref(self):
        raw = [dict(id="E1.1",tool="measure",text="区域 1 · 中心长短径 15 × 10 px")]
        for claim in ("区域 1的中心长短径 15 × 10 mm。", "区域 2的中心长短径 15 × 10 px。",
                      "工具读数　长径 17 mm", "标本号 S01", "按原文日期，2026-01-08"):
            self.assertFalse(case_audit.supported(claim,raw),claim)
        self.assertTrue(case_audit.supported("区域 1的中心长短径 15 × 10 px。",raw))

    def test_scope_never_drops_modality_or_organ_on_retry(self):
        self.assertFalse(knowledge_scope.compatible("胸部 CT","甲状腺超声指南","同时提及胸部 CT"))
        self.assertFalse(knowledge_scope.compatible("甲状腺 CT","甲状腺超声指南","CT"))
        self.assertFalse(knowledge_scope.compatible("病理 视野","甲状腺超声指南","病理结果"))
        self.assertTrue(knowledge_scope.compatible("病理 视野","病理切片手册","视野范围"))
        self.assertTrue(knowledge_scope.compatible("前列腺磁共振","前列腺 MRI 手册","模拟描述"))
        data = dict(plan={"goal":"查背景"},evidence=[])
        with patch.object(case_archive,"references",return_value=dict(items=[],unavailable=False)) as lookup:
            case_archive.integrate_references(data,None,None,"前列腺磁共振测量",self.fail,lambda:None)
            self.assertEqual(lookup.call_args.args[2],"前列腺 MRI")

    def test_mixed_headers_require_confirmation(self):
        with patch.object(case_agent,"choose",return_value=("pathology","本机模型")):
            for title in ("超声报告","病理报告及超声报告"):
                result = case_agent.assign(case_agent.Assignment(question="核对各科资料",kind="document",excerpt=title))
                self.assertEqual(result["role"],"")

    def test_normal_side_is_not_a_second_target(self):
        result = self.consult(("ultrasound","模拟超声报告：甲状腺右叶未见异常，左叶结节 1.2 × 0.8 cm。"),
                              question="请整理超声报告尺寸并核对侧别")
        self.assertFalse(result["blocked"])
        self.assertIn("左叶 12 × 8 mm",result["report"])
        self.assertNotIn("没有可对照的编号或侧别",result["report"])
        self.assertNotIn("右侧",str(result["roles"][0]["fields"]))

    def test_named_targets_checked_separately_even_when_order_changes(self):
        us = ("ultrasound","甲状腺左叶结节 12 × 8 mm，目标号 A1。甲状腺右叶结节 8 × 6 mm，目标号 A2。")
        for side in ("左","右"):
            result = self.consult(us,("radiology",f"影像所见，目标号 A2，右侧。目标号 A1，{side}侧。"),
                                  question="核对各目标号和侧别")
            self.assertEqual(result["blocked"],side=="右")
            self.assertIn("A1",str(result["comparisons"]))
            if side=="左":
                self.assertEqual(result["assessment"]["fusion"][0]["status"],"direct")
                self.assertIn("A2",result["assessment"]["fusion"][0]["reason"])
            else:
                self.assertTrue(result["case"]["tasks"])
                self.assertTrue(result["assessment"]["questions"])


@unittest.skipIf(mdt is None, "requires api extras")
class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_uncertain_upload_cannot_use_expected_answer_to_proceed(self):
        def assign(body):
            self.assertIn(body.excerpt,agent_benchmark.NOTES.values())
            return dict(role="",via="待确认")
        with patch.object(case_agent,"assign",side_effect=assign),patch.object(mdt,"conference") as run:
            result = await agent_benchmark.run(None)
            run.assert_not_called()
        self.assertEqual(result["setup"],dict(pending=4,complete=False))
        self.assertEqual(result["follow"]["n"],0)
