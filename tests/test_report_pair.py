from io import BytesIO
from threading import Event
import unittest
from unittest.mock import patch

try:
    import pymupdf
    from PIL import Image
    from med_evidence import mdt, report_scan
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None,"requires API and imaging extras")
class ReportPair(unittest.TestCase):
    current = "病例号 C01，检查日期 2026-03-01。目标号 A1，甲状腺左叶结节 14 × 9 mm。"
    prior = "病例号 C01，检查日期 2026-01-02。目标号 A1，甲状腺左叶结节 1.2 × 0.8 cm。"

    def pair(self,old,role="ultrasound",current=None):
        body = mdt.Consultation(question="核对两期报告的尺寸差值",team=[role,"qc"],
            sources=[dict(role=role,tool="note",text=current or self.current),
                     dict(role=role,tool="previous",text=old)])
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            return mdt.conference(body,lambda _:None,Event(),None)

    def test_cited_change(self):
        for role in ("ultrasound","radiology"):
            r = self.pair(self.prior,role)
            self.assertFalse(r["blocked"])
            self.assertIn("差值 +2.0 mm",r["report"])
            answer=r["assessment"]["answer"]["lines"]
            self.assertIn("差值 +2.0 mm",answer[0]["text"])
            self.assertEqual(answer[0]["refs"],["E2.1","E1.1"])
            evidence={row["id"]:row for row in r["evidence"]}
            pair=[evidence[k] for k in answer[0]["refs"]]
            self.assertFalse(mdt.case_audit.supported(answer[0]["text"].replace("+2.0","+8.0"),pair))
            self.assertEqual(r["trends"][0]["refs"],["E2.1","E1.1"])
            self.assertNotIn("E2.1",[f["ref"] for f in r["roles"][0]["fields"]])

    def test_unconfirmed_stain_and_uncalibrated_measurement(self):
        body=mdt.Consultation(question="核对资料并生成报告",team=list(mdt.DEPARTMENTS),automatic=True,sources=[
            dict(role="pathology",tool="slide",text="染色未确认，仅检查图块显示范围，未运行 H&E 相似视野检索。\n图块 1 · 亮度 18–240"),
            dict(role="ultrasound",tool="measure",text="区域 1 · 中心长短径 100 × 80 px，面积 6500 px²")])
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            r=mdt.conference(body,lambda _:None,Event(),None)
        self.assertFalse(r["blocked"])
        self.assertEqual({role["role"] for role in r["roles"]},{"pathology","ultrasound","qc"})
        self.assertEqual(r["assessment"]["fusion"][0]["status"],"unlinked")
        self.assertEqual(len(r["assessment"]["limits"]),2)
        self.assertIn("未运行 H&E",r["report"])
        self.assertEqual(r["assessment"]["audit"]["failures"],[])
        self.assertNotIn("临床科",str(r["assessment"]["coverage"]))

    def test_mismatched_case_target_or_side(self):
        for term in ("C01","A1","左叶","甲状腺"):
            r = self.pair(self.prior.replace(term,{"左叶":"右叶","甲状腺":"乳腺"}.get(term,"B03")))
            self.assertTrue(r["blocked"])
            self.assertIn("不一致",r["trends"][0]["text"])

    def test_prior_heading_is_not_an_embedded_comparison(self):
        pair = self.pair("既往超声报告："+self.prior)
        self.assertIn("差值 +2.0 mm",pair["assessment"]["answer"]["lines"][0]["text"])
        self.assertFalse(pair["blocked"])
        pair = self.pair(self.prior.replace("1.2","上次为 1.2"))
        self.assertIn("暂不作差",pair["trends"][0]["text"])

    def test_unconfirmed_report(self):
        for a,b in [("2026-01","2026-05"),("检查日期","计划检查日期"),("病例号 C01",""),
                    ("目标号 A1",""),("cm","px"),("1.2","约 1.2"),("左叶",""),
                    ("1.2","-1.2"),("1.2","1×2×1.2"),("1.2","未见 1.2"),("1.2","4×5 mm，1.2"),
                    ("左叶结节","左叶结节。淋巴结")]:
            with self.subTest(a=a,b=b):
                self.assertIn("暂不作差",self.pair(self.prior.replace(a,b))["trends"][0]["text"])

    def test_scan_keeps_original_text_and_review_label_on_restore(self):
        from med_evidence import case_archive
        body=mdt.Consultation(question="整理原文",team=["clinical","qc"],
            sources=[dict(role="clinical",tool="document",text=self.current,item=1,ocr_reviewed=True)])
        restored=case_archive.resume_inputs(body)["sources"]
        self.assertTrue(restored[0]["ocr_reviewed"])
        self.assertEqual(restored[0]["text"],self.current)
        with self.assertRaises(ValueError):
            mdt.Consultation(question=body.question,team=body.team,sources=[dict(restored[0],tool="note",item=None)])

    def test_requires_current_for_same_department(self):
        with self.assertRaises(ValueError):
            mdt.Consultation(question="整理报告",team=["ultrasound","qc","clinical"],
                sources=[dict(role="ultrasound",tool="previous",text=self.prior),
                         dict(role="clinical",tool="note",text=self.current)])

    def test_scan_pages_and_spacing(self):
        with pymupdf.open() as d:
            d.new_page(width=50,height=50)
            d.new_page(width=50,height=50)
            raw=d.tobytes()
        with patch.object(report_scan,"recognize",return_value=["检 查 结 果","A 1 1 2 mm"]) as recognize:
            result=report_scan.scan(raw)
            self.assertEqual(len(recognize.call_args.args[0]),2)
            self.assertEqual(result["text"],"检查结果\n\nA 1 1 2 mm")
        with patch.object(report_scan,"recognize",return_value=["报告"," "]):
            with self.assertRaisesRegex(ValueError,"第 2 页"):
                report_scan.scan(raw)

    def test_scan_rejects_invalid_or_multipage_tiff(self):
        buf=BytesIO()
        img=Image.new("L",(20,20))
        img.save(buf,format="TIFF",save_all=True,append_images=[img])
        for raw in (buf.getvalue(),b"bad"):
            with self.assertRaises(ValueError):
                report_scan.scan(raw)
