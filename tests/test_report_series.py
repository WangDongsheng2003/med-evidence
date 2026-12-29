from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from med_evidence.api import create_app
from med_evidence.report_series import Document, Review, review


def us(year, quote, case="DEMO"):
    return Document(role="ultrasound", text=f"超声报告\n病例号 {case}\n检查日期 {year}-05-06\n甲状腺{quote}。")


def confirmed(docs, groups):
    preview = review(Review(documents=docs))
    return review(Review(documents=docs, revision=preview["revision"], confirmed=True, groups=groups))


class ReportSeriesTests(unittest.TestCase):
    def setUp(self):
        self.docs = [us(2026,"右叶上极结节约 1.2×0.8×0.6 cm"),
                     us(2024,"右叶上极结节 8×6×5 mm"), us(2025,"右叶上极结节 10×7×5 mm")]
        self.groups = [["R2.1","R3.1","R1.1"]]

    def test_preview_then_confirm(self):
        x = review(Review(documents=self.docs))
        self.assertEqual(x["suggestions"], self.groups)
        self.assertEqual(x["tracks"], [])
        self.assertFalse(x["summary"])
        self.assertNotIn("核对跨科记录",x["trace"])
        self.assertNotIn("计算已确认差值",x["trace"])
        final = confirmed(self.docs, [["R1.1","R2.1","R3.1"]])
        self.assertEqual(final["tracks"],[dict(keys=self.groups[0], total=4, deltas=[2,2])])
        self.assertIn("[R1.1 第4行]",final["summary"])
        self.assertIn("末次减首次 +4 mm",final["summary"])
        self.assertNotIn("计算已确认差值",confirmed(self.docs,[])["trace"])

    def test_cannot_change_inputs_or_reuse_points(self):
        with self.assertRaises(ValueError):
            review(Review(documents=self.docs,groups=self.groups))
        old = review(Review(documents=self.docs))
        with self.assertRaises(ValueError):
            review(Review(documents=self.docs[::-1],confirmed=True,revision=old["revision"]))
        for groups in [self.groups*2,[["R1.1","R1.1"]],[["R1.1","R8.1"]],[["R1.1"]]]:
            with self.assertRaises(ValueError):
                confirmed(self.docs,groups)

    def test_explicit_pairing_only_same_side_is_insufficient(self):
        docs = [us(2024,"左叶结节 6.3×5 mm"),us(2025,"左叶结节 0.61×0.5 cm")]
        self.assertFalse(review(Review(documents=docs))["suggestions"])
        self.assertEqual(confirmed(docs,[["R1.1","R2.1"]])["tracks"][0]["total"],-0.2)

    def test_multiple_nodules_reversed_order_and_ambiguity(self):
        docs=[us(2025,"右叶上极结节 6×5 mm。左叶下极结节 10×7 mm"),
              us(2026,"左叶下极结节 11×7 mm。右叶上极结节 7×5 mm")]
        suggested=review(Review(documents=docs))["suggestions"]
        self.assertEqual(suggested,[["R1.1","R2.2"],["R1.2","R2.1"]])
        self.assertEqual(len(confirmed(docs,suggested)["tracks"]),2)
        docs[0]=us(2025,"右叶上极结节 6×5 mm。右叶上极结节 10×7 mm")
        self.assertEqual(review(Review(documents=docs))["suggestions"],[])

    def test_invalid_or_incomparable_readings(self):
        for quote in ["左叶上极结节 8×7×6 mm", "右叶上极结节 6×7×8", "右叶上极结节 <6×7×8 mm",
                      "右叶上极结节 10×8 mm","右叶下极结节 9×8×7 mm","右叶上极结节 7×6×5 px",
                      "右叶上极结节 7×6×5 mm，既往 8×7×6 mm"]:
            with self.subTest(quote=quote), self.assertRaises(ValueError):
                confirmed([self.docs[0],us(2025,quote)],[["R1.1","R2.1"]])
        for heading in ["报告日期 2024-02-01","预约检查日期 2024-02-01","检查日期 2024-02-30",
                        "检查日期 2024-01-02\n检查日期 2024-02-02",""]:
            old=Document(role="ultrasound",text=heading+"\n甲状腺右叶上极结节 7×6×5 mm")
            with self.subTest(heading=heading), self.assertRaises(ValueError):
                confirmed([self.docs[0],old],[["R1.1","R2.1"]])

    def test_case_mismatch_duplicate_and_conflicting_sides(self):
        for extra in [us(2023,"右叶上极结节 3×2 mm","OTHER"),self.docs[0],
                      Document(role="clinical",text="左叶结节穿刺取材，标本号 M8。")]:
            x=confirmed([*self.docs,extra],self.groups)
            self.assertTrue(x["blocked"])
            self.assertFalse(x["tracks"] or x["summary"])
        x=confirmed([us(2025,"右叶目标号 N7 结节 7×5 mm"),us(2026,"左叶目标号 N7 结节 9×5 mm")],[])
        self.assertTrue(x["blocked"])

    def test_specimen_and_time(self):
        docs=[Document(role="clinical",text="穿刺取材日期 2026-04-12，标本号 S6。"),
              Document(role="pathology",text="接收日期 2026-04-11，标本号 S6。")]
        self.assertTrue(confirmed(docs,[])["blocked"])
        docs[1]=Document(role="pathology", text="接收日期 2026-04-13，标本号 S7。")
        self.assertTrue(confirmed(docs,[])["blocked"])
        docs[1]=Document(role="pathology", text="接收日期 2026-04-13，标本号 S6。")
        self.assertIn("取材",confirmed(docs,[])["summary"])

    def test_specimen_on_separate_lines_same_original(self):
        docs=[Document(role="clinical",text="取材日期 2026-04-12\n标本号 S6。"),
              Document(role="pathology", text="接收日期 2026-04-13\n标本号 S6。")]
        result=confirmed(docs,[])
        self.assertIn("标本时间顺序", result["summary"])
        self.assertNotIn("标本与日期需对应", result["summary"])
        docs[1]=Document(role="pathology", text="接收日期 2026-04-11\n标本号 S6。")
        self.assertTrue(confirmed(docs,[])["blocked"])

    def test_separate_organs_and_ocr_transcripts(self):
        doc=Document(role="ultrasound",text="检查日期 2026-04-12\n乳腺右侧结节 5×3 mm",ocr=True)
        result=confirmed([doc],[])
        self.assertEqual(result["items"][0]["rows"],[])
        self.assertIn("核对后转录",result["summary"])
        self.assertNotIn("提取甲状腺超声读数",result["trace"])

    def test_missing_identifier_and_uncertain_laterality(self):
        a=Document(role="ultrasound", text="检查日期 2026年1月3日\n甲状腺左叶未见异常。甲状腺右叶上极结节 10×6 mm。")
        b=Document(role="clinical", text="右叶穿刺取材")
        x=confirmed([a,b],[])
        self.assertFalse(x["blocked"])
        self.assertIn("病例归属待确认",x["summary"])
        self.assertIn("跨科目标未关联",x["summary"])

    def test_pdf_import_then_series(self):
        import pymupdf
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((45, 70), "检查日期 2025-02-03\n甲状腺右叶上极结节 10x8 mm",fontname="china-s")
            raw=pdf.tobytes()
        with TemporaryDirectory() as work:
            with TestClient(create_app(Path(work)/"db",Path(work)/"model")) as client:
                text=client.post("/reports/import",files={"file":("report.pdf",raw)}).json()["text"]
                out=client.post("/reports/series",json={"documents":[{"role":"ultrasound","text":text}]})
                item=out.json()["items"][0]
                self.assertEqual(item["date"],"2025-02-03")
                self.assertEqual(item["rows"][0]["maximum_mm"],10)

    def test_summary_without_comparison(self):
        b=Review(documents=self.docs,compare=False)
        x=review(b)
        self.assertNotIn("筛选可比记录",x["trace"])
        self.assertEqual(x["suggestions"],[])
        self.assertRaises(ValueError,review,Review(documents=self.docs,compare=False,confirmed=True,
                                                   revision=x["revision"],groups=self.groups))

    def test_api_private_response_and_strict_inputs(self):
        with TemporaryDirectory() as work:
            with TestClient(create_app(Path(work)/"db",Path(work)/"model")) as client:
                body=Review(documents=self.docs).model_dump()
                r=client.post("/reports/series",json=body)
                self.assertEqual(r.status_code,200)
                self.assertEqual(r.headers["cache-control"],"no-store")
                for extra in [dict(documents=body["documents"]*5),dict(confirmed=True),dict(tool="vision")]:
                    r=client.post("/reports/series",json={**body,**extra})
                    self.assertEqual(r.status_code,422)
                    self.assertNotIn("DEMO",r.text)
