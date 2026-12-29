from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import pymupdf
from fastapi.testclient import TestClient
from pypdf import PdfReader

from med_evidence import library, report_tools
from med_evidence.api import create_app
from med_evidence.index import search_index


class FollowupTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.search = Mock(wraps=search_index)
        self.client = TestClient(create_app(self.root/"db", self.root/"model", search=self.search))
        self.addCleanup(self.client.close)
        self.docs = [dict(role="ultrasound",text=f"甲状腺超声报告\n检查日期 202{n}-02-12\n"
                         f"甲状腺右叶上极低回声结节，每期摘录 {size}×5 mm。")
                     for n,size in [(6,12),(3,7),(5,10)]]
        self.groups = [["R1.1","R2.1","R3.1"]]
        self.endpoint = "/reports/series"

    def confirm(self, docs=None, groups=None):
        request = dict(documents=docs or self.docs)
        preview = self.client.post(self.endpoint,json=request).json()
        self.assertNotIn("receipt",preview)
        request.update(confirmed=True, groups=self.groups if groups is None else groups,
                       revision=preview["revision"])
        result = self.client.post(self.endpoint,json=request).json()
        self.payload = dict(review=request, receipt=result["receipt"])
        return result

    def ask(self, question):
        response = self.client.post(self.endpoint+"/ask",json=dict(self.payload,question=question))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers["cache-control"],"no-store")
        return response.json()

    def test_image_links_and_numeric_guardrails(self):
        self.confirm()
        link = dict(source="R1.1",fingerprint="a"*64,width=200,height=100,
                    day="2026-02-12",side="右",plane="横切",confirmed=True,
                    points=[dict(x=10,y=10),dict(x=40,y=50)])
        path = self.endpoint+"/images"

        def post(*links):
            return self.client.post(path,json=dict(self.payload,links=links))

        note = post(link).json()["notes"][0]
        self.assertIn("50.00 px",note)
        self.assertIn("未标定",note)
        self.assertNotIn("复测减报告",note)
        measured = dict(link,axis=1,aligned=True,ruler=dict(marks=link["points"],mm=13))
        result = post(measured)
        self.assertEqual(result.headers["cache-control"],"no-store")
        self.assertIn("复测减报告 +1.00 mm",result.json()["notes"][0])
        frame = dict(modality="US",series=2,number=9,pitch=[0.4,0.1])
        sliced = dict(link,axis=1,aligned=True,frame=frame)
        self.assertIn("16.28 mm",post(sliced).json()["notes"][0])
        for change in [dict(source="R1"),dict(source="R1.2"),dict(source="R2.1"),
                       dict(confirmed=False),dict(side="左"),dict(side=""),dict(day=""),dict(day="2026-02-30"),
                       dict(aligned=False),dict(plane=""),dict(axis=3),dict(ruler=None),dict(points=None),
                       dict(frame=frame),dict(width=20),dict(frame=dict(frame,modality="CT"),ruler=None),
                       dict(ruler=dict(marks=[dict(x=0,y=0),dict(x=1,y=1)],mm=10)),dict(override=1)]:
            with self.subTest(change=change):
                self.assertEqual(post(dict(measured,**change)).status_code,422)
        self.assertEqual(post(link,link).status_code,422)
        self.payload.update(links=[measured])
        self.assertIn("+1.00 mm",self.ask("查看原图复测")["answer"])
        self.assertNotIn("+1.00 mm",self.ask("最大径变化")["answer"])
        self.payload.update(receipt="0"*64)
        self.assertEqual(post(link).status_code,409)

    def test_pdf_image_privacy_and_limits(self):
        from base64 import b64encode
        from hashlib import sha256
        from PIL import Image
        result = self.confirm([dict(role="radiology",text="检查日期 2025-02-12\nCT 所见待核，左肺描述。")],[])
        self.assertEqual(result["items"][0]["image_lines"][0]["key"],"R1.L2")
        link = dict(source="R1.L2",fingerprint="b"*64,width=200,height=100,confirmed=True,
                    frame=dict(modality="CT",series=1,number=3))
        payload = dict(self.payload,links=[link])

        def pdf(**change):
            return self.client.post(self.endpoint+"/pdf",json=dict(payload,**change))

        buffer = BytesIO()
        Image.new("RGB",(200,100),"gray").save(buffer,"JPEG")
        preview = b64encode(buffer.getvalue()).decode()
        link["preview_id"] = sha256(buffer.getvalue()).hexdigest()
        self.assertEqual(pdf(links=[dict(link,side="右")]).status_code,422)
        self.assertEqual(pdf(links=[dict(link,source="R1.L1")]).status_code,422)
        self.assertEqual(pdf(links=[dict(link,preview_id="0"*64)],previews=[preview]).status_code,422)
        for previews,count in [([],0),([preview],1)]:
            response = pdf(previews=previews)
            self.assertEqual(response.status_code,200)
            with pymupdf.open(stream=response.content,filetype="pdf") as doc:
                self.assertEqual(sum(len(p.get_images()) for p in doc),count)
                self.assertIn("原图与报告复核","".join(p.get_text() for p in doc))
        for previews in [["bad"],[preview,preview]]:
            self.assertEqual(pdf(previews=previews).status_code,422)
        self.assertEqual(pdf(previews=[preview],links=[dict(link,width=80)]).status_code,422)

    def packet(self):
        response = self.client.post(self.endpoint+"/pdf",json=self.payload)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers["content-type"],"application/pdf")
        self.assertEqual(response.headers["cache-control"],"no-store")
        return [page.extract_text() for page in PdfReader(BytesIO(response.content)).pages]

    def test_trend_and_local_answers(self):
        data=self.confirm()
        points=data["tracks"][0]["points"]
        self.assertEqual([p["mm"] for p in points],[7,10,12])
        self.assertEqual([p["ref"] for p in points],["R2.1","R3.1","R1.1"])
        info=self.ask("最大径变化多少？")
        self.assertEqual(info["kind"],"records")
        self.assertIn("末次减首次 +5 mm",info["answer"])
        self.assertIn("末次较前一次 +2 mm",info["answer"])
        self.assertIn("2025-02-12",self.ask("检查时间线")["answer"])
        self.assertIn("病例号",self.ask("有哪些待核事项")["answer"])
        self.assertEqual(self.ask("这个低回声是恶性吗？")["kind"],"unavailable")
        self.assertEqual(self.ask("高回声是什么意思？")["kind"],"unavailable")
        self.search.assert_not_called()

    def test_location_is_not_an_echo_attribute(self):
        data=self.confirm()
        self.assertIn("低回声",data["topics"])
        self.assertNotIn("极低回声",data["topics"])
        self.assertEqual(data["items"][0]["rows"][0]["echo"],"低回声")
        row=report_tools.extract_nodules("右叶下极极低回声结节，约 7 mm。")["rows"][0]
        self.assertEqual(row["echo"],"极低回声")

    def test_mention_and_pathology_queries_use_sources_only(self):
        self.confirm([*self.docs,dict(role="pathology", text="病理报告\n镜下所见待核。")])
        self.assertEqual(self.ask("哪次提到了低回声？")["refs"],["R2.1","R3.1","R1.1"])
        self.assertEqual(self.ask("第2组最大径是多少？")["kind"],"unavailable")
        self.assertIn("镜下所见待核", self.ask("查看病理摘录")["answer"])
        self.assertEqual(self.ask("查看病理摘录")["refs"],["R4.L2"])
        self.search.assert_not_called()

    def manual(self, phrase):
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((36,72),phrase,fontname="china-s")
            pdf.save(self.root/"甲状腺超声测试.pdf")
        library.sync(self.root/"db",self.root)

    def test_local_quote_and_absence_of_patient_tokens(self):
        self.manual("模拟词典。低回声：本段为测试定义。")
        self.confirm()
        result=self.ask("编号 TEST987 的低回声是什么意思")
        self.assertEqual(result["kind"],"literature")
        self.assertEqual(set(result["refs"]),set(self.groups[0]))
        citation=result["citations"][0]
        self.assertEqual(citation["text"],"低回声：本段为测试定义。")
        self.assertEqual(citation["page"],1)
        self.assertIn(citation["text"],library.show(self.root/"db",citation["evidence_id"])["text"])
        for call in self.search.call_args_list:
            self.assertIn(call.args[1],["甲状腺 超声 低回声 定义","低回声"])

    def test_no_substring_definition_or_unverified_answer(self):
        self.manual("极低回声：仅供测试。低回声出现多次。")
        self.confirm()
        self.assertFalse(self.ask("低回声是什么意思？")["citations"])
        self.assertEqual(self.ask("低回声是什么意思？")["kind"],"unavailable")

    def test_stale_or_unconfirmed_inputs_block_both_operations(self):
        self.confirm()
        for change in [dict(confirmed=False),dict(groups=[]),dict(documents=self.docs[::-1])]:
            body = dict(self.payload, review=dict(self.payload["review"],**change))
            self.assertEqual(self.client.post(self.endpoint+"/pdf",json=body).status_code,409)
            self.assertEqual(self.client.post(self.endpoint+"/ask",json=dict(body,question="日期")).status_code,409)
        forged=dict(self.payload, summary="伪造数字")
        self.assertEqual(self.client.post(self.endpoint+"/pdf",json=forged).status_code,422)

    def test_export_is_rebuilt_and_question_is_not_embedded(self):
        self.confirm()
        self.ask("私人问题 REF999")
        text="\n".join(self.packet())
        for phrase in ["复诊资料摘要","末次减首次", "+5 mm","R3.1","复诊时可向医生核实"]:
            self.assertIn(phrase,text)
        self.assertNotIn("REF999",text)
        self.confirm(groups=[])
        self.assertEqual(self.ask("最大径变化多少？")["kind"],"unavailable")
        self.assertIn("未确认跨期配对",self.packet()[0])

    def test_pdf_continuations_keep_last_source(self):
        docs=[dict(role="ultrasound", text=f"检查日期 2025-{i:02}-02\n"+(
            "甲状腺左叶结节 6×5 mm。甲状腺右叶结节 7×5 mm。\n"*5)) for i in range(1,13)]
        self.confirm(docs,[])
        pages=self.packet()
        self.assertGreater(len(pages),1)
        self.assertIn("R12.10","\n".join(pages))
        self.assertIn("复诊时可向医生核实",pages[-1])
        for i,text in enumerate(pages,1):
            self.assertIn(f"第 {i} 页",text)
