from threading import Event
import unittest
from unittest.mock import patch
import json

try:
    from fastapi import FastAPI
    import httpx
    from med_evidence import mdt
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None,"requires api extras")
class CaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.body = dict(question="核对资料",team=list(mdt.DEPARTMENTS),sources=[
            dict(role=role,tool="note",text="记录"+str(i)+"左侧。") for i,role in enumerate(mdt.SOURCES)])

    def test_two_rounds_and_evidence_isolation(self):
        seen = []
        delivered = []
        def choose(prompt,data,choices):
            if "本科资料" in data:
                self.assertNotIn("其他科室",data)
                self.assertNotIn("已投递意见",data)
                self.assertEqual(len(data["本科资料"]),1)
                seen.append(data["本科资料"][0]["id"])
            if "其他科室" in data:
                self.assertEqual(len(seen),4)
                self.assertNotIn("qc",data["其他科室"])
                role=data["本轮科室"]
                self.assertNotIn(role,data["其他科室"])
                self.assertEqual(set(data["其他科室"]),set(mdt.SOURCES)-{role})
                self.assertFalse(set(choices)-set(data["其他科室"])-{"limited","consistent"})
                self.assertEqual(list(data["已投递意见"]),list(mdt.SOURCES))
                delivered.append(data["已投递意见"])
            return choices[0]
        with patch.object(mdt,"local_choice",side_effect=choose):
            result=mdt.conference(mdt.Consultation(**self.body),lambda _:None,Event(),None)
        self.assertFalse(result["blocked"])
        self.assertEqual(len(result["deliveries"]),20)
        self.assertEqual(len(delivered),5)
        self.assertTrue(all(item==delivered[0] for item in delivered))
        self.assertEqual(len(set(r for role in result["roles"] for r in role["runs"])),10)
        self.assertEqual({row["id"] for row in result["evidence"]},set(seen))
        self.assertIn("[E2.1]",result["roles"][0]["review"])

    def test_one_specialty_and_multiple_sources(self):
        self.body["sources"]=[
            dict(role="ultrasound",tool="note",text="保留选区。核对读数。"),
            dict(role="ultrasound",tool="document",text="模拟资料。"),
            dict(role="ultrasound",tool="box_measure",text="选区 25 px，未标定。")]
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            report=mdt.conference(mdt.Consultation(**self.body),lambda _:None,Event(),None)
        self.assertEqual(len(report["evidence"]),3)
        self.assertIn("保留选区。核对读数。",report["report"])
        self.assertIn("仅记录像素",report["report"])
        self.assertIn("无法交叉核对",report["roles"][-1]["review"])
        self.assertNotIn("未识别到明确冲突",report["report"])

    def test_omitted_excerpt_still_triggers_review(self):
        self.body["sources"][1]["text"]="示例。"*110+"右侧。"
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            report=mdt.conference(mdt.Consultation(**self.body),lambda _:None,Event(),None)
        self.assertTrue(report["blocked"])
        self.assertIn("临床科提及右侧",report["report"])

    def test_irrelevant_selection_cannot_confirm_agreement(self):
        def choose(prompt,data,choices):
            if "本科资料" in data:
                return "none"
            if "其他科室" in data:
                self.assertNotIn("consistent",choices)
            return choices[0]
        with patch.object(mdt,"local_choice",side_effect=choose):
            report=mdt.conference(mdt.Consultation(**self.body),lambda _:None,Event(),None)
        self.assertIn("相关性待核",report["report"])
        self.assertNotIn("未识别到明确冲突",report["report"])

    def test_conflicts_and_model_failure(self):
        self.body["sources"][0]["text"]="记录为右侧。"
        body = mdt.Consultation(**self.body)
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            report=mdt.conference(body,lambda _:None,Event(),None)
        self.assertTrue(report["blocked"])
        self.assertIn("侧别待核对",report["report"])
        self.assertNotIn("未识别到明确冲突",report["report"])
        self.assertEqual(report["report"].count("暂缓合并"),1)
        self.assertTrue(all("暂缓合并" in row["review"] for row in report["roles"]))
        self.body["sources"]=self.body["sources"][1:2]
        with patch.object(mdt,"local_choice",side_effect=mdt.vision.Unavailable):
            result=mdt.conference(mdt.Consultation(**self.body),lambda _:None,Event(),None)
        self.assertTrue(result["blocked"])
        self.assertEqual(sum(r["status"]=="missing" for r in result["roles"]),3)
        stop = Event()
        with self.assertRaises(InterruptedError):
            mdt.conference(body,lambda _:stop.set(),stop,None)

    def test_scope(self):
        for role, tool in [("clinical","vision"),("pathology","measure"),("qc","note"),("radiology","run")]:
            with self.assertRaises(ValueError):
                mdt.Consultation(**{**self.body,"sources":[dict(role=role,tool=tool,text="示例")]})
        for team in [["clinical","pathology"],["qc","qc"],["qc","clinical"]]:
            with self.assertRaises(ValueError):
                mdt.Consultation(**{**self.body,"team":team})

    def run_case(self, *sources):
        data = dict(self.body, sources=[dict(role=k,tool=t,text=s) for k,t,s in sources])
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            return mdt.conference(mdt.Consultation(**data),lambda _:None,Event(),None)

    def test_peer_ids_and_time_keep_original_quote_even_outside_model_ranking(self):
        case = self.run_case(
            ("clinical","document","核对资料。"*65+"标本号 S-01，取材时间 2026年3月6日。"),
            ("pathology","note","标本编号 S-01，接收日期 2026/03/05。"))
        self.assertTrue(case["blocked"])
        issue = case["comparisons"][0]
        self.assertEqual(issue["title"],"标本时间待核对")
        self.assertEqual(issue["roles"],["clinical","pathology"])
        self.assertIn("2026-03-06",issue["message"])
        self.assertIn("E1.66",issue["refs"])
        self.assertIn("2026年3月6日",case["report"])
        self.assertLessEqual(set(issue["refs"]),{r["id"] for r in case["evidence"]})
        self.assertEqual([r["role"] for r in case["roles"] if 0 in r["comparisons"]],
                         ["clinical","pathology","qc"])
        self.assertIn("核对取材记录日期",case["roles"][1]["followups"][0]["action"])
        self.assertIn("接收登记",case["roles"][3]["followups"][0]["action"])
        self.assertFalse(case["roles"][0]["followups"])

    def test_specimen_join_requires_agreement_and_distinct_roles(self):
        for text in ("标本号 S02","标本号 S01、标本号 S02"):
            result=self.run_case(("clinical","note","标本号 S01，采样日期 2026-06-02。"),
                                 ("pathology","document",text+"，接收日期 2026-06-01。"))
            self.assertTrue(result["blocked"])
            self.assertIn("标本号待核对",result["summary"])
            self.assertNotIn("标本时间",result["report"])
        unpaired=self.run_case(("clinical","note","取材日期 2026-06-02。"),
                               ("pathology","note","标本号 S01，接收日期 2026-06-01。"))
        self.assertIn("标本号缺少对照",unpaired["report"])
        self.assertNotIn("标本时间",unpaired["report"])
        split=self.run_case(("clinical","note","标本号 S01。"),
                            ("clinical","document","采集日期 2026-06-02。"),
                            ("pathology","note","标本号 S01，接收日期 2026-06-01。"))
        self.assertIn("标本与日期需对应",split["report"])
        self.assertNotIn("标本时间",split["report"])

    def test_specialty_fields_are_distinct_from_machine_observations(self):
        case = self.run_case(
            ("radiology","note","CT 所见，目标编号 A1。"),
            ("clinical","document","主诉为模拟情况。检验记录 TSH 2.0 mIU/L。标本号 A7，取材日期 2026-05-05。"),
            ("ultrasound","document","甲状腺左叶结节约 1.2 × 0.8 cm，目标编号 A1。"),
            ("ultrasound","measure","中心径 18 × 11 px。"),
            ("pathology","note","标本号 A7，接收日期 2026-05-06。"),
            ("pathology","slide","局部亮度范围 20–245。"),
            ("pathology","vision","模型文字里有标本号 Z3，右侧。"))
        self.assertFalse(case["blocked"])
        self.assertEqual({r["title"] for r in case["comparisons"]},
                         {"目标号记录相同","标本号记录相同","标本时间顺序"})
        self.assertIn("12 × 8 mm",case["report"])
        self.assertIn("仅记录像素",case["details"])
        self.assertIn("局部图像检查",case["report"])
        self.assertIn("TSH 2.0 mIU/L",case["report"])
        self.assertNotIn("Z3",str(case["roles"][3]["fields"]))
        self.assertNotIn("报告尺寸",str(case["roles"][1]["fields"]))

    def test_invalid_dates_missing_specimen_and_unrelated_measurements(self):
        case=self.run_case(("ultrasound","note","其他部位结节约 15 × 9 mm。"),
                           ("clinical","note","检查日期 2026-02-30。"),
                           ("pathology","slide","预览亮度范围 16–235。"))
        self.assertIn("日期待核",case["report"])
        self.assertIn("病理科需补充标本信息",case["report"])
        self.assertNotIn("报告尺寸",case["report"])
        self.assertNotIn("标本时间",case["report"])

    def test_explicit_ids_never_cross_namespaces(self):
        clean=self.run_case(("radiology","note","目标号 001。"),("pathology","note","标本号 002。"))
        self.assertFalse(clean["blocked"])
        mixed=self.run_case(("radiology","note","目标编号 001。"),("ultrasound","note","病灶编号 002。"))
        self.assertTrue(mixed["blocked"])
        self.assertIn("目标号待核对",mixed["summary"])
        with self.assertRaises(ValueError):
            self.run_case(("clinical","slide","局部图像检查"))

    def test_keep_ids_intact_on_chunk_boundary(self):
        case = self.run_case(("clinical","document","字"*195+"标本号 S014，取材日期 2026-01-02。"),
                             ("pathology","note","标本号 S014，接收日期 2026-01-03。"))
        self.assertIn("标本时间顺序",case["report"])
        self.assertFalse(case["blocked"])

    async def test_stream_and_guard(self):
        app=FastAPI()
        mdt.mount(app)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://localhost") as c:
            path="/assistant/mdt"
            self.assertEqual((await c.post(path,json=self.body)).status_code,403)
            with patch.object(mdt.assistant,"schedule",side_effect=ValueError), patch.object(
                    mdt,"runtime",return_value=None), patch.object(
                    mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
                response=await c.post(path,json=self.body,headers={"X-Med-Evidence":"local"})
            self.assertEqual(response.headers["cache-control"],"no-store")
            records=[json.loads(row) for row in response.text.splitlines()]
            stages = [row["stage"] for row in records[:-1]]
            self.assertEqual([s for s in stages if s in ("独立分析","交叉复核")],["独立分析"]*5+["交叉复核"]*5)
            self.assertIn("依据反馈回查本科资料",stages)
            self.assertGreater(stages.index("依据反馈回查本科资料"),stages.index("交叉复核"))
            self.assertEqual(len(records[-1]["result"]["roles"]),5)
            self.assertFalse(mdt.SLOT.locked())

