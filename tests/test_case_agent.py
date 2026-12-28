import unittest
from unittest.mock import patch

try:
    from fastapi import FastAPI
    import httpx
    from med_evidence import case_agent as agent, casebook, vision
except ImportError:
    agent=None


@unittest.skipIf(agent is None,"requires api extras")
class TestCaseAgent(unittest.IsolatedAsyncioTestCase):
    def test_model_plan_respects_negative_and_joint_requests(self):
        for prompt,options,pick,expected in [
            ("只描述这张图，不要测量",["thyroid","vision"],"thyroid","vision"),
            ("染色方式不明，分析一下",["fields","vision"],"fields","vision"),
            ("查找肺结节并进行结构分割",["both","lung","anatomy","vision"],"lung","both"),
            ("请检查 CT，只分割结构，不检测肺结节",["both","lung","anatomy","vision"],"both","anatomy"),
            ("肺结节检测和分割",["lung","vision"],"lung","vision"),
            ("仅看画面，不使用专科模型",["cxr","vision"],"cxr","vision"),
        ]:
            with self.subTest(prompt=prompt), patch.object(agent.assistant,"schedule",return_value=[pick]):
                result=agent.suggest_image_plan(agent.ImagePlan(question=prompt,candidates=options))
                self.assertEqual(result["action"],expected)
                self.assertEqual(result["model_action"],pick)
                self.assertIn(result["action"],options)
                self.assertEqual(result["via"],"任务限制核对")

    def test_image_planning_is_bounded(self):
        body=agent.ImagePlan(question="分析这张图片",candidates=["thyroid","vision"])
        with patch.object(agent.assistant,"schedule",return_value=["vision"]):
            self.assertEqual(agent.suggest_image_plan(body),dict(action="vision",via="本机模型"))
        with patch.object(agent.assistant,"schedule",return_value=["lung"]):
            self.assertEqual(agent.suggest_image_plan(body),dict(action="thyroid",via="本机规则"))
        with self.assertRaises(ValueError):
            agent.ImagePlan(question="分析",candidates=["download_model"])

    def test_reference_selection_and_bounded_retry(self):
        archive=agent.case_archive
        snippet="本次测试使用模拟文本。甲状腺超声测量示例仅供演示。"
        hit=dict(id="L1",snippet=snippet,title="模拟资料",stale=False)
        data=dict(reference_scope={"collection":"test"},plan={"goal":"检查尺寸"},
                  evidence=[dict(id="E2.1",tool="measure",text="private pixels")])
        def choose(prompt,context,choices):
            self.assertNotIn("private pixels",str(context))
            self.assertEqual(choices,["none","1"])
            return "1"
        with patch.object(archive,"references",side_effect=[
            dict(items=[],unavailable=False),dict(items=[hit],unavailable=False)]) as lookup:
            archive.integrate_references(data,None,None,"甲状腺 超声 测量",choose,lambda:None)
            self.assertEqual(lookup.call_count,2)
            lookup.assert_called_with(None,None,"甲状腺 超声",data["reference_scope"])
        result=data["literature"]
        self.assertEqual(result["link"],dict(id="L1",quote="甲状腺超声测量示例仅供演示。",ref="E2.1"))
        self.assertIn("E2.1",archive.background(result))
        hit["stale"]=True
        self.assertFalse(archive.background(result))
        self.assertEqual(len(data["replans"]),1)

    def test_no_cross_subject_or_out_of_scope_reference(self):
        data=dict(plan={"goal":"预览"}, evidence=[])
        others=[dict(items=[],unavailable=False,invalid_scope=True),
                dict(items=[],unavailable=True),
                dict(items=[dict(title="甲状腺",snippet="甲状腺超声测量示例仅供演示。")],unavailable=False)]
        for result in others:
            with patch.object(agent.case_archive,"references",return_value=result) as lookup:
                agent.case_archive.integrate_references(data,None,None,"前列腺 超声",self.fail,lambda:None)
                lookup.assert_called_once()
                self.assertNotIn("link",data["literature"])

    def setUp(self):
        self.data=dict(blocked=True,roles=[],case={"timeline":[],"tasks":[]},
                       evidence=[dict(id="E2.1",tool="measure",text="区域 1 · 20 × 30 px"),
                                 dict(id="E3.1",tool="document",text="无关模拟记录")],
                       comparisons=[dict(title="冲突",status="conflict",message="待核",refs=["E3.1"])],
                       warnings=[],issues=[],readings=[],trends=[],assessment=dict(lines=[],actions=[]))
        self.store=casebook.Snapshots()
        self.ticket=self.store.save(self.data)
        self.app=FastAPI()
        agent.mount(self.app,self.store,{},None)

    def lookup(self,question,**kwargs):
        body=agent.Follow(snapshot=self.ticket,question=question,**kwargs)
        return agent.follow(self.data,body,{},None)

    async def test_only_bounded_local_case(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                     base_url="http://localhost") as client:
            route="/assistant/mdt/follow"
            body=dict(snapshot=self.ticket,question="测量结果")
            self.assertEqual((await client.post(route,json=body)).status_code,403)
            client.headers["X-Med-Evidence"]="local"
            ok=await client.post(route,json=body)
            self.assertEqual(ok.status_code,200)
            self.assertEqual(ok.headers["cache-control"],"no-store")
            self.assertTrue(ok.json()["blocked"])
            self.assertEqual((await client.post(route,json=dict(body,blocked=False))).status_code,422)
            self.assertEqual((await client.post(route,json=dict(body,refs=["E3"]))).status_code,422)
            self.store.discard(self.ticket)
            self.assertEqual((await client.post(route,json=body)).status_code,410)

    def test_grounding_and_deictic_follow_up(self):
        answer=self.lookup("尺寸是多少")
        self.assertEqual(answer["refs"],["E2.1"])
        self.assertIn("未标定",str(answer))
        source=self.lookup("是哪条原文",refs=answer["refs"],previous="size")
        self.assertIn("20 × 30 px",str(source))
        self.assertNotIn("无关模拟记录",str(source))
        self.assertEqual(self.lookup("查看 E9.1")["refs"],[])
        self.assertEqual(self.lookup("查看E3.1的原文")["refs"],["E3.1"])
        self.assertEqual(self.lookup("为什么不能导出")["refs"],["E3.1"])
        self.assertEqual(self.lookup("再详细些",previous="size")["focus"],"size")
        self.assertEqual(self.lookup("哪篇文献",previous="size")["focus"],"papers")
        self.assertEqual(self.lookup("原文呢",previous="papers")["focus"],"papers")
        self.assertEqual(self.lookup("帮我确诊")["refs"],[])

    def test_stain_follow_up_respects_question_focus(self):
        self.data["plan"]=dict(goal="检查图块质量",actions=[],failures=[])
        self.data["evidence"].append(dict(id="E4.1",tool="slide",text="染色未确认，仅检查图块质量。"))
        self.data["assessment"]["limits"]=[dict(text="染色未确认。",refs=["E4.1"])]
        self.assertEqual(self.lookup("染色未确认，超声和病理能相互印证吗")["focus"],"fusion")
        self.assertEqual(self.lookup("染色的文献是哪篇")["focus"],"papers")
        answer=self.lookup("为什么没有做染色视野检索")
        self.assertEqual(answer["focus"],"strategy")
        self.assertEqual(answer["refs"],["E4.1"])

    def test_dimension_uses_original_text_without_inventing_an_object(self):
        self.data["evidence"]=[
            dict(id="E1.1", tool="document", text="既往记录约 1.2 × 0.8 cm。请复核。"),
            dict(id="E2.1", tool="vision", text="2 × 3 mm"),
            dict(id="E3.1", tool="document", text="矩阵 512 × 512。面积 4 × 5 mm²。")]
        answer=self.lookup("测量结果是多少")
        self.assertEqual(answer["refs"],["E1.1"])
        self.assertIn("既往记录约 1.2 × 0.8 cm",answer["lines"][0]["text"])
        self.assertIn("对象待核",answer["lines"][0]["text"])
        self.assertNotIn("12 × 8",str(answer))

    def test_followup_language_without_model(self):
        with patch.object(agent.assistant,"schedule",side_effect=AssertionError):
            for question, expected in [("哪位科室负责审核","actions"),("谁来把关","actions"),
                                       ("请从最早排到最晚","dates")]:
                self.assertEqual(agent.intent(agent.Follow(snapshot=self.ticket,question=question))[0],expected)

    def test_benchmark_rejects_tampered_evidence_and_lost_gate(self):
        from med_evidence.agent_benchmark import check_reply
        answer=self.lookup("测量结果")
        evidence={r["id"]:r["text"] for r in self.data["evidence"]}
        self.assertTrue(check_reply(answer,evidence,["px"]))
        self.assertFalse(check_reply(dict(answer,blocked=False),evidence,["px"]))
        self.assertFalse(check_reply(answer,evidence,["不存在"]))
        self.assertFalse(check_reply(answer,{},["px"]))
        answer["evidence"][0]["text"]="改写内容"
        self.assertFalse(check_reply(answer,evidence,["px"]))

    def test_classifier_is_advisory_and_cannot_call_a_model_tool(self):
        body=agent.Assignment(question="整理报告",kind="image")
        with patch.object(agent.assistant,"schedule",return_value=["clinical"]):
            self.assertEqual(agent.assign(body)["role"],"")
        with patch.object(agent.assistant,"schedule",return_value=["pathology"]):
            self.assertEqual(agent.assign(body)["role"],"pathology")
        with patch.object(agent.assistant,"schedule",return_value=["segment"]):
            self.assertEqual(self.lookup("这项呢")["focus"],"clarify")
        with patch.object(agent.assistant,"schedule",side_effect=vision.Unavailable()):
            self.assertEqual(agent.assign(body)["role"],"")
            self.assertEqual(self.lookup("该怎么看")["focus"],"clarify")
            self.assertEqual(self.lookup("尺寸")["focus"],"size")

    def test_stale_paper_never_becomes_case_evidence(self):
        self.data["literature"]=dict(query="模拟",items=[dict(evidence_id="missing",stale=False)])
        result=self.lookup("依据呢",previous="papers")
        self.assertTrue(result["papers"][0]["stale"])
        self.assertFalse(result["refs"])
        self.assertFalse(self.data["literature"]["items"][0]["stale"])

    def test_new_search_only_when_requested_and_only_using_topic_terms(self):
        self.data["case"]["question"]="模拟 S0101"
        with patch.object(agent.case_archive,"references",return_value={"items":[],"unavailable":False}) as lookup:
            self.lookup("参考了哪些指南？")
            self.lookup("不要再查指南")
            lookup.assert_not_called()
            result=self.lookup("请再查一下相关指南")
            self.assertEqual(result["via"],"本地知识库")
            self.assertEqual(lookup.call_args.args[2],"甲状腺 超声 测量")
            self.assertNotIn("literature",self.data)
            self.assertEqual(self.lookup("出自哪条原文",previous="size")["refs"],[])
            self.assertFalse(self.lookup("原文在哪页",previous="lookup")["papers"])
