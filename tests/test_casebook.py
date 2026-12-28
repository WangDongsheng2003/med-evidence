"""Synthetic records and small pixel fixtures only."""
import base64
import hashlib
from io import BytesIO
import json
import unittest
from threading import Event
from unittest.mock import patch

try:
    from fastapi import FastAPI
    import httpx
    from PIL import Image
    from med_evidence import casebook, mdt
except ImportError:
    mdt = None


def material(role,text,item=None):
    return dict(role=role,tool="document",text=text,item=item)


def case(*sources):
    return dict(team=list(mdt.DEPARTMENTS),automatic=True,question="模拟会诊，核对取材时间和标本号",sources=list(sources))


@unittest.skipIf(mdt is None,"requires api extras")
class BookTests(unittest.IsolatedAsyncioTestCase):
    def run_case(self, body, previous=None):
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            return mdt.conference(mdt.Consultation(**body),lambda _:None,Event(),None,previous=previous)

    def test_scope_and_dates(self):
        body=case(material("clinical","检验日期 2026-01-03。CRP 3 mg/L。",1),
                  material("clinical","入院日期 2026-01-01。主诉：模拟记录。",2),
                  material("pathology","取材日期 2026-01-02。标本号 SIM1。",3))
        result=self.run_case(body)
        self.assertEqual({r["role"] for r in result["roles"]},{"clinical","pathology","qc"})
        self.assertEqual(len(result["case"]["manifest"]),3)
        self.assertEqual([r["refs"][0] for r in result["case"]["timeline"]],["E2.1","E3.1","E1.1"])
        self.assertTrue({"E1.1","E2.1"}<=set(next(r for r in result["roles"] if r["role"]=="clinical")["refs"]))
        for invalid in (dict(item=1),dict(item=7),dict(tool="note"),dict(figure="a"*64)):
            with self.assertRaises(ValueError):
                mdt.Consultation(**case(body["sources"][0],dict(body["sources"][1],**invalid)))

    def test_conflict_reread_and_version_binding(self):
        a=material("clinical","取材日期 2026-01-01。标本号 S01。",1)
        b=material("pathology","接收日期 2026-01-02。标本号 S02。",2)
        first=self.run_case(case(a,b))
        self.assertTrue(first["blocked"])
        jobs=first["case"]["tasks"]
        self.assertEqual({j["role"] for j in jobs},{"pathology","clinical"})
        self.assertIn("S02",str(jobs))
        missing=self.run_case(case(a),first)
        for prior in (missing,self.run_case(case(a),missing)):
            self.assertTrue(prior["blocked"])
            self.assertIn("缺少可比原文",str(prior["case"]["changes"]))
        revised=self.run_case(case(a,dict(b,text=b["text"].replace("S02","S01"))),first)
        self.assertEqual(revised["case"]["number"],first["case"]["number"])
        self.assertEqual(revised["case"]["revision"],2)
        self.assertIn("本轮记录一致",revised["report"])
        self.assertNotIn("S02",revised["report"])
        self.assertFalse(revised["blocked"])
        self.assertNotEqual(self.run_case(case(a))["case"]["number"],first["case"]["number"])

    def test_preview_and_document_are_cited_separately(self):
        result=self.run_case(case(material("ultrasound","甲状腺超声左叶结节约 1.1 × 0.8 cm。",1),
            dict(role="ultrasound",tool="measure",text="中心长短径 120 × 81 px。")))
        task=result["case"]["tasks"][0]
        self.assertIn("未标定",task["rows"][0]["text"])
        self.assertEqual(task["rows"][0]["refs"],["E2.1","E1.1"])

    def test_snapshot_expiry_and_capacity(self):
        cache=casebook.Snapshots(limit=1)
        old=cache.save({"one":1})
        new=cache.save({"two":2})
        self.assertIsNone(cache.get(old))
        self.assertNotIn("one",cache.get(new))
        cache.discard(new)
        self.assertIsNone(cache.get(new))
        expired=casebook.Snapshots(ttl=0)
        self.assertIsNone(expired.get(expired.save({})))

    def test_failed_extra_image_keeps_other_evidence_and_blocks_export(self):
        body=case(material("radiology","影像所见：模拟记录。",1),
                  dict(role="radiology",tool="vision",item=2,text="保留的模拟读数。"))
        result=self.run_case(dict(body,unavailable=[dict(role="radiology",tool="vision",item=3)]))
        self.assertTrue(result["blocked"])
        self.assertIn("补充图片 3",result["report"])
        self.assertIn("保留的模拟读数",result["report"])
        with self.assertRaises(ValueError):
            mdt.Consultation(**body,unavailable=[dict(role="radiology",tool="vision",item=2)])

    async def test_report_gate_expiry_and_bound_figure(self):
        try:
            from pypdf import PdfReader
            import reportlab
        except ImportError:
            self.skipTest("requires PDF dependencies")
        app=FastAPI()
        mdt.mount(app)
        image=BytesIO()
        Image.new("RGB",(32,32),"teal").save(image,"PNG")
        blob=image.getvalue()
        param=case(material("clinical","主诉：合成资料。检验日期 2026-01-01。",1),
                   dict(role="radiology",tool="vision",item=2,text="明暗分布模拟观察。",
                        figure=hashlib.sha256(blob).hexdigest()))
        route="/assistant/mdt/pdf"
        headers={"X-Med-Evidence":"local"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://localhost") as client:
            async def send(body):
                with patch.object(mdt.assistant,"schedule",side_effect=ValueError),patch.object(
                        mdt,"runtime",return_value=None),patch.object(
                        mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
                    response=await client.post("/assistant/mdt",json=body,headers=headers)
                return json.loads(response.text.splitlines()[-1])["result"]
            async def pdf(body):
                return await client.post(route,json=body,headers=headers)
            result=await send(param)
            req=dict(snapshot=result["snapshot"],verified=True)
            self.assertEqual((await client.post(route,json=req)).status_code,403)
            self.assertEqual((await pdf(dict(req,snapshot="0"*48))).status_code,410)
            self.assertEqual((await pdf(dict(req,verified=False))).status_code,409)
            self.assertEqual((await pdf(dict(req,report="client replacement"))).status_code,422)
            self.assertEqual((await pdf(dict(req,images=True,figures={"E2.1":"AAAA"}))).status_code,422)
            report=await pdf(dict(req,images=True,figures={"E2.1":base64.b64encode(blob).decode()}))
            self.assertEqual(report.status_code,200)
            self.assertEqual(report.headers["cache-control"],"no-store")
            reader=PdfReader(BytesIO(report.content))
            text="".join(page.extract_text() for page in reader.pages)
            self.assertIn("合成资料",text)
            self.assertIn(result["case"]["number"],text)
            self.assertNotIn(req["snapshot"],text)
            self.assertEqual(sum(len(page.images) for page in reader.pages),1)
            plain=PdfReader(BytesIO((await pdf(req)).content))
            self.assertFalse(any(page.images for page in plain.pages))
            blocked=await send(case(material("clinical","标本号 S01。"),material("pathology","标本号 S02。")))
            self.assertEqual((await pdf(dict(req,snapshot=blocked["snapshot"]))).status_code,409)
            revised=await send(dict(param,revision_of=result["snapshot"]))
            self.assertEqual(result["case"]["number"],revised["case"]["number"])
            self.assertEqual(revised["case"]["revision"],2)
