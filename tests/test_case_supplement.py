import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import httpx
    import pymupdf
    from fastapi import FastAPI
    from med_evidence import mdt
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None, "requires api extras")
class SupplementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        app = FastAPI()
        mdt.mount(app, db=Path(temp.name)/"case.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost",
                                        headers={"X-Med-Evidence":"local"})
        self.addAsyncCleanup(self.client.aclose)
        self.enterContext(patch.object(mdt, "runtime", return_value=None))
        self.enterContext(patch.object(mdt, "local_choice", side_effect=lambda p,d,c:c[0]))
        self.enterContext(patch.object(mdt.assistant, "schedule", side_effect=ValueError))
        self.histo = self.enterContext(patch.object(mdt.histology, "consult", return_value=dict(
            tool="histology", text="抽取 3 个视野用于对照。", model="test", seconds=1, via="local",
            images=["preview-placeholder"], items=["示例"])))
        self.rad = self.enterContext(patch.object(mdt.radiology, "consult", side_effect=AssertionError))
        self.base = dict(question="核对目标号和标本号", team=["ultrasound","pathology","qc"], automatic=True,
                         sources=[dict(role="ultrasound", tool="measure", text="中心长短径 16 × 8 px，目标号 T5",
                                       figure="b"*64)],
                         histology=dict(confirmed_he=True, width=400, height=400, separate_blocks=True,
                                        anchor=0, tiles=["a"*mdt.histology.ENCODED, "b"*mdt.histology.ENCODED]))
        self.us = dict(role="ultrasound", text="超声原文，目标号 T5，左侧。")
        self.path = dict(role="pathology", text="病理登记，标本号 S6，左侧。")
        self.sample = dict(role="clinical", text="模拟送检单，目标号 T5，取材送检标本号 S6。")

    async def post(self, path, body, status=200):
        response = await self.client.post("/assistant/mdt"+path, json=body)
        self.assertEqual(response.status_code, status, response.text[:200])
        if status!=200:
            return
        if path in ("", "/supplement"):
            packet = json.loads(response.text.splitlines()[-1])
            self.assertNotIn("error", packet)
            return packet["result"]
        return response.json()

    async def append(self, parent, *docs, status=200):
        return await self.post("/supplement", dict(snapshot=parent["snapshot"], documents=docs, confirmed=True), status)

    async def propose(self,first,question,draft=None):
        reply=await self.post("/follow",dict(snapshot=first["snapshot"],question=question,interactive=True,draft=draft))
        return reply["continuation"]

    async def test_conversation_edits_do_not_run_tools_or_write_facts(self):
        first=await self.post("",self.base)
        hint=await self.propose(first,"继续")
        self.assertEqual(hint["kind"],"ask")
        self.assertIn("核对尺寸和单位",hint["suggestions"])
        plan=await self.propose(first,"再结合指南和这份报告核对一下，生成综合报告")
        self.assertEqual(plan["work"]["steps"],["append","search","report"])
        self.assertIn("超声",plan["work"]["query"])
        plan=await self.propose(first,"加上时间线",plan["work"])
        plan=await self.propose(first,"取消查指南",plan["work"])
        self.assertEqual(plan["work"]["steps"],["append","timeline","report"])
        self.assertFalse(plan["work"]["query"])
        plan=await self.propose(first,"改为只核对尺寸和单位",plan["work"])
        self.assertEqual(plan["work"]["steps"],["measurements"])
        self.assertEqual((await self.propose(first,"取消计划",plan["work"]))["kind"],"cancel")
        self.assertEqual((await self.propose(first,"重新分割并测量"))["kind"],"image")
        self.assertEqual((await self.propose(first,"核对检验结果"))["kind"],"ask")
        self.assertEqual((await self.propose(first,"生成报告，不需要指南"))["work"]["steps"],["report"])
        read=await self.post("/follow",dict(snapshot=first["snapshot"],question="测量结果是多少？",interactive=True))
        self.assertEqual(read["focus"],"size")
        self.assertEqual(read["memory"]["count"],1)
        read=await self.post("/follow",dict(snapshot=first["snapshot"],question="查看科室回执",
                                             interactive=True,draft=plan["work"]))
        self.assertNotIn("continuation",read)
        self.assertEqual(self.histo.call_count,1)

    async def test_conversational_paraphrase_can_only_propose_a_bounded_check(self):
        first=await self.post("",self.base)
        text="帮我按发生先后把几份材料排一遍"
        with patch.object(mdt.assistant,"schedule",return_value=["timeline"]) as model:
            plan=await self.propose(first,text,dict(steps=["report"]))
            self.assertEqual(plan["work"]["steps"],["timeline","report"])
            self.assertEqual(plan["via"],"本机模型")
            self.assertNotIn("T5",str(model.call_args))
            self.assertNotIn("segment",model.call_args.args[1])
            await self.propose(first,"取消计划",plan["work"])
            model.assert_called_once()
        for reply in (["segment"],[],["labs","report"]):
            with patch.object(mdt.assistant,"schedule",return_value=reply):
                self.assertEqual((await self.propose(first,text))["kind"],"ask")
        self.assertEqual(self.histo.call_count,1)

    async def test_new_goal_without_reupload_reuses_scoped_image_only_records(self):
        first=await self.post("",dict(self.base,reference_scope={"collection":"限定范围"}))
        work=(await self.propose(first,"核对尺寸并结合甲状腺超声指南生成报告"))["work"]
        body=dict(snapshot=first["snapshot"],task=work,confirmed=True,documents=[])
        with patch.object(mdt.case_archive,"references",return_value=dict(items=[],unavailable=False)) as lookup:
            second=await self.post("/supplement",body)
        self.assertTrue(lookup.called)
        self.assertEqual(lookup.call_args.args[-1],{"collection":"限定范围","source":""})
        self.assertEqual(second["case"]["revision"],2)
        self.assertEqual(second["case"]["number"],first["case"]["number"])
        self.assertEqual(second["case"]["supplement"]["added"],0)
        self.assertIn("measurements",second["case"]["supplement"]["steps"])
        self.assertEqual(set(a["key"] for a in second["plan"]["actions"]),{"measurements","units"})
        report=await self.post("/supplement",dict(body,task=dict(steps=["report"])))
        self.assertFalse({"measurements","units","timeline"} & {a["key"] for a in report["plan"]["actions"]})
        self.assertFalse(second["blocked"])
        self.assertFalse(second["figures"])
        self.assertNotIn("preview-placeholder",str(second))
        self.assertEqual(self.histo.call_count,1)
        self.rad.assert_not_called()
        await self.post("",dict(question="空会诊",team=["clinical","qc"],sources=[]),422)
        for extra in (dict(confirmed=False),dict(snapshot="f"*48),dict(task=dict(steps=["new_image"])),
                      dict(task=dict(steps=["append"])),dict(task=dict(steps=["search"])),
                      dict(task=dict(steps=["report"],query="无权限扩大检索范围")),
                      dict(task=dict(steps=["report"],reference_scope={})),dict(documents=[self.path])):
            await self.post("/supplement",{**body,**extra},410 if "snapshot" in extra else 422)

    async def test_recheck_only_changed_text_and_refresh_all_cross_checks(self):
        first=await self.post("",dict(question="核对标本号和目标归属",automatic=True,
            team=["ultrasound","pathology","qc"],
            sources=[dict(tool="document",**doc) for doc in (self.us,self.path)]))
        work=(await self.propose(first,"补充临床送检单，再核对归属并生成报告"))["work"]
        self.assertEqual(work["role"],"clinical")
        second=await self.post("/supplement",dict(snapshot=first["snapshot"],documents=[self.sample],task=work,confirmed=True))
        info=second["case"]["supplement"]
        self.assertEqual(set(info["reused_roles"]),{"ultrasound","pathology"})
        self.assertEqual(info["updated_roles"],["clinical"])
        self.assertIn("bridge",[pair["status"] for pair in second["assessment"]["fusion"]])
        self.assertFalse(second["blocked"])
        result=await self.post("/follow",dict(snapshot=first["snapshot"],question="哪些记录能相互印证？"))
        self.assertNotIn("经取材记录关联",str(result))
        correction=dict(role="pathology",text="补充登记，右侧，标本号 S6。")
        third=await self.post("/supplement",dict(snapshot=second["snapshot"],task=work,documents=[correction],confirmed=True))
        self.assertEqual(third["case"]["supplement"]["updated_roles"],["pathology"])
        self.assertTrue(third["blocked"])
        await self.post("/supplement",dict(snapshot=third["snapshot"],task=dict(steps=["report"]),
                                             documents=[],confirmed=True),409)
        self.assertEqual((await self.propose(third,"生成报告"))["kind"],"blocked")

    async def test_incremental_review_rebinds_refs_even_after_restore(self):
        first = await self.post("", self.base)
        self.assertFalse(first["blocked"])
        self.assertEqual(first["assessment"]["fusion"][0]["status"],"unlinked")
        self.assertEqual({r["role"] for r in first["assessment"]["needed"]},{"clinical","ultrasound","pathology"})
        answer = await self.post("/follow", dict(snapshot=first["snapshot"], question="还需要补充什么资料？"))
        self.assertEqual(answer["focus"], "needed")
        self.assertEqual(len(answer["lines"]), 3)
        second = await self.append(first, self.us, self.path)
        self.assertEqual(second["assessment"]["fusion"][0]["status"], "unlinked")
        self.assertEqual([r["role"] for r in second["assessment"]["needed"]], ["clinical"])
        self.assertEqual(second["figures"], {})
        self.assertNotIn("preview-placeholder", str(second))
        self.assertIn("未重新分析影像", second["report"])
        self.assertEqual(second["case"]["supplement"]["links"][0]["previous_ref"], "E1.1")
        self.assertEqual(second["case"]["supplement"]["links"][0]["ref"], "E3.1")
        saved = await self.post("/archive", dict(snapshot=second["snapshot"]))
        restored = await self.post("/restore", saved)
        self.assertTrue(restored["inputs"]["hadImages"])
        third = await self.append(restored["result"], self.sample)
        self.assertEqual(third["case"]["number"],first["case"]["number"])
        self.assertEqual(third["case"]["parent"],second["room"])
        self.assertEqual(third["case"]["revision"],3)
        self.assertFalse(third["blocked"])
        self.assertFalse(third["assessment"]["needed"])
        self.assertIn("仅并列 → 经取材记录关联", third["report"])
        self.assertIn("影像归属需另行核实", third["report"])
        self.assertEqual(self.histo.call_count, 1)
        self.rad.assert_not_called()
        self.assertEqual(third["readings"][0]["ref"], "E5.1")
        self.assertEqual({r["id"]:r["tool"] for r in third["evidence"]},
                         {"E1.1":"document","E2.1":"document","E3.1":"document","E4.1":"measure","E5.1":"histology"})
        answer = await self.post("/follow", dict(snapshot=third["snapshot"], question="与上一版相比有什么变化？"))
        self.assertEqual(answer["focus"], "changes")
        self.assertIn("经取材记录关联", str(answer))
        self.assertTrue(set(answer["refs"]) <= {e["id"] for e in third["evidence"]})
        size = await self.post("/follow", dict(snapshot=third["snapshot"], question="测量结果是多少？"))
        self.assertIn("E4.1", size["refs"])
        pdf = await self.client.post("/assistant/mdt/pdf", json=dict(snapshot=third["snapshot"],verified=True))
        self.assertEqual(pdf.status_code, 200)
        with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
            text = "".join("".join(page.get_text() for page in doc).split())
        self.assertIn("未重新分析影像", text)
        self.assertIn("关联变化", text)
        # Reopening the first version never exposes the new records.
        old = await self.post("/follow", dict(snapshot=first["snapshot"], question="资料归属？"))
        self.assertNotIn("S6", str(old))

    async def test_conflict_blocks_further_appends_and_pdf(self):
        first = await self.post("", self.base)
        case = await self.append(first,self.us,self.path,dict(role="clinical",text="目标号 T5，取材标本号 S7。"))
        self.assertTrue(case["blocked"])
        self.assertIn("标本号待核对",case["report"])
        await self.append(case,self.sample,status=409)
        await self.post("/pdf",dict(snapshot=case["snapshot"],verified=True),409)

    async def test_append_does_not_accept_scope_override_tools_or_duplicates(self):
        first = await self.post("", self.base)
        valid = dict(snapshot=first["snapshot"], confirmed=True, documents=[self.us])
        for extra in (dict(confirmed=False),dict(confirmed=1),dict(reference_scope={}),dict(team=["qc"]),
                      dict(documents=[dict(self.us,tool="measure")]), dict(documents=[dict(self.us,role="qc")]),
                      dict(documents=[dict(self.us,text="sk-"+"x"*20)]),dict(documents=[])):
            await self.post("/supplement",dict(valid, **extra),422)
        await self.post("/supplement",dict(valid,snapshot="a"*48),410)
        await self.append(first, self.us, dict(role="clinical",text=self.us["text"].replace(" ", "")),status=422)
        second = await self.append(first,self.us)
        await self.append(second,self.us,status=422)
        await self.append(second,*(dict(role="pathology",text=f"记录 {n}") for n in range(6)),status=422)
        self.assertEqual(self.histo.call_count,1)

    async def test_human_binding_is_version_scoped_and_referenced(self):
        case = await self.post("",dict(question="核对目标号",team=["ultrasound","qc"],automatic=True,
            sources=[dict(role="ultrasound",tool="measure",text="区域 1 · 中心长短径 20 × 11 px"),
                     dict(self.us,tool="document")]))
        self.assertFalse(case["assessment"]["bindings"])
        self.assertEqual(case["assessment"]["binding_options"][0]["region"],"1")
        item = dict(image="E1.1",region="1",target="T5")
        req = dict(snapshot=case["snapshot"],confirmed=True,documents=[])
        for invalid in ([dict(item,target="T9")],[dict(item,image="E2.1")],[dict(item,region="2")],[item,item]):
            await self.post("/supplement",dict(req,bindings=invalid),422)
        result = await self.post("/supplement",dict(req,bindings=[item]))
        self.assertFalse(result["blocked"])
        link, = result["assessment"]["bindings"]
        self.assertEqual(link["refs"],["E2.1","E1.1"])
        self.assertIn("人工核对归属",result["report"])
        self.assertNotIn("20 × 11 mm",result["report"])
        reply = await self.post("/follow", dict(snapshot=result["snapshot"],question="核对资料归属"))
        self.assertIn("人工核对归属",str(reply))
        revised = await self.append(result,dict(self.us,text="目标号 T6，右侧。"))
        self.assertFalse(revised["assessment"]["bindings"])

    async def test_two_regions_need_distinct_explicit_choices(self):
        image="区域 1 · 中心长短径 45 × 28 px\n区域 2 · 中心长短径 20 × 11 px"
        report="目标号 A1，甲状腺左叶结节 12 × 7 mm。目标号 B2，甲状腺右叶结节 9 × 5 mm。"
        first=await self.post("",dict(question="核对报告与区域",team=["ultrasound","qc"],automatic=True,
            sources=[dict(role="ultrasound",tool="measure",text=image),dict(self.us,tool="document",text=report)]))
        a=dict(image="E1.1",region="1",target="B2")
        b=dict(a,region="2",target="A1")
        req=dict(snapshot=first["snapshot"],confirmed=True,documents=[])
        await self.post("/supplement",dict(req,bindings=[a,dict(b,target="B2")]),422)
        result=await self.post("/supplement",dict(req,bindings=[a,b]))
        self.assertFalse(result["blocked"],result["issues"])
        links=result["assessment"]["bindings"]
        self.assertEqual(len(links),2)
        self.assertIn("45 × 28 px",links[0]["reading"])
        self.assertIn("9 × 5 mm",links[0]["quote"])
        proof={r["id"]:r for r in result["evidence"]}
        check=mdt.case_audit.verified_binding
        for edit in (dict(region="2"),dict(quote=links[1]["quote"]),dict(reading=links[1]["reading"])):
            self.assertFalse(check(dict(links[0],**edit),result["assessment"]["binding_options"],
                                   proof,{ref:"ultrasound" for ref in proof}))

    async def test_tentative_bridge_and_removed_pair(self):
        first = await self.post("", dict(question="核对编号",team=["ultrasound","pathology","qc"],
            sources=[dict(d,tool="document") for d in [self.us,self.path]]))
        second = await self.append(first,dict(role="clinical",text="目标号 T5，拟取材送检标本号 S6。"))
        self.assertTrue(all(p["status"]=="unlinked" for p in second["assessment"]["fusion"]))
        self.assertEqual(second["case"]["supplement"]["links"],[])
        third = await self.post("",dict(revision_of=second["snapshot"],question="核对编号",
            team=["ultrasound","qc"],sources=[dict(self.us,tool="document")]))
        self.assertTrue(all(not r["refs"] for r in third["case"]["link_changes"]))
        self.assertIn("本版缺少对照资料",third["report"])
        self.histo.assert_not_called()
