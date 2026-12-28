"""Synthetic multi-exam reports. No images or clinical data are required."""
import copy
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

try:
    from med_evidence import case_targets, mdt
except ImportError:
    mdt = None


EXAMS = [(Path(__file__).resolve().parents[1]/"examples"/"visits"/f"0{i}.txt").read_text(
    encoding="utf-8").strip() for i in (3,1,2)]


def consult(texts, image=None):
    sources=[dict(role="ultrasound",tool="document",item=i,text=text) for i,text in enumerate(texts,1)]
    if image:
        sources.insert(0,dict(role="ultrasound",tool="measure",text=image))
    body=mdt.Consultation(question="按目标对照历次检查尺寸，核实来源。",team=["ultrasound","qc"],sources=sources)
    with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
        return mdt.conference(body,lambda _:None,Event(),None)


@unittest.skipIf(mdt is None,"requires workbench")
class TargetTests(unittest.TestCase):
    def test_three_exams_two_targets_and_mixed_units(self):
        result=consult(EXAMS)
        self.assertFalse(result["blocked"],result["issues"])
        index=result["assessment"]["targets"]
        self.assertEqual(len(index["rows"]),6)
        self.assertEqual(len(result["case"]["timeline"]),3)
        self.assertEqual(len(result["assessment"]["coverage"][0]["refs"]),3)
        changes=index["changes"]
        self.assertEqual(len(changes),4)
        first,second=[r for r in changes if r["target"]=="A1"]
        self.assertIn("差值 +1.0 mm",first["text"])
        self.assertEqual(first["refs"],["E2.1","E3.1"])
        self.assertEqual(second["refs"],["E3.1","E1.1"])
        self.assertIn("2026-03-02 14.0 mm",second["text"])
        self.assertIn("原文「甲状腺左叶上极探及",result["report"])
        follow=mdt.case_agent.follow(result,mdt.case_agent.Follow(snapshot="f"*48,question="查看目标号 A1 的历次尺寸"),
                                    {"ultrasound":"超声科"},None)
        self.assertIn("14.0 mm",str(follow["lines"]))
        self.assertNotIn("B2",str(follow["lines"]))
        self.assertNotIn("最大径差值",str(result["assessment"]["display_lines"]))

    def test_ambiguity_and_conflicts(self):
        for needle,change,blocked in [("1.4","约1.4",False),("C01","C04",True),
                ("左叶","右叶",True),("上极","下极",True),("3月","2月",False),
                ("于2026","拟于2026",False),("上极","",False)]:
            with self.subTest(change=change):
                r=consult([EXAMS[0].replace(needle,change),*EXAMS[1:]])
                a=[c for c in r["assessment"]["targets"]["changes"] if c["target"]=="A1"]
                self.assertEqual(len(a),1)
                self.assertIn("暂不作差",a[0]["text"])
                self.assertEqual(r["blocked"],blocked,r["issues"])

    def test_modalities_are_not_interchangeable(self):
        inputs=[dict(id=f"E{i}.1",tool="document",text=t.replace("超声",modality))
                for i,(t,modality) in enumerate(zip(EXAMS,["CT","MRI","CT"]),1)]
        index=case_targets.build({"radiology":inputs})
        self.assertEqual(len(index["changes"]),2)
        self.assertTrue(all("检查方式不同" in r["text"] for r in index["changes"]))

    def test_pdf_target_table_includes_all_dates_and_one_copy_of_each_change(self):
        try:
            import pymupdf
            import reportlab
        except ImportError:
            self.skipTest("requires PDF dependencies")
        result=consult(EXAMS)
        pdf=mdt.case_pdf.render(result,{k:v[0] for k,v in mdt.DEPARTMENTS.items()},[])
        with pymupdf.open(stream=pdf,filetype="pdf") as doc:
            text="".join(page.get_text() for page in doc)
            self.assertIn("报告目标对照",text)
            self.assertEqual(text.count("最大径差值"),4)
            self.assertIn("2026-03-02",text)
            for page in doc:
                for box in page.get_text("blocks"):
                    self.assertGreaterEqual(box[0],35)
                    self.assertLess(box[2],page.rect.width-35)
                    self.assertLess(box[3],page.rect.height-12)

    def test_originals_only_and_replay_checks_entire_tuple(self):
        row=dict(id="E1.1",tool="document",text=EXAMS[0])
        source={"ultrasound":[row,dict(row,id="E2.1",text=EXAMS[1])]}
        proof=source["ultrasound"]
        owners={r["id"]:"ultrasound" for r in proof}
        index=case_targets.build(source)
        self.assertTrue(case_targets.verify(index,proof,owners,source))
        for key,field in (("rows","mm"),("rows","quote"),("rows","side"),("changes","text"),("changes","refs")):
            changed=copy.deepcopy(index)
            changed[key][0][field]="incorrect"
            self.assertFalse(case_targets.verify(changed,proof,owners,source))
        for tool,text in [("vision",EXAMS[0]),("note","甲状腺左叶未见 11×9 mm 结节"),
                          ("note","目标号 A1，甲状腺左叶结节 11 × 9 px")]:
            self.assertEqual(case_targets.build({"ultrasound":[dict(row,tool=tool,text=text)]})["rows"],[])

    def test_regions_reference_originals_without_matching_by_order(self):
        image="区域 1 · 中心长短径 30 × 10 px\n区域 2 · 中心长短径 20 × 8 px"
        result=consult(EXAMS[:1],image)
        opts=result["assessment"]["binding_options"]
        self.assertEqual([o["region"] for o in opts],["1","2"])
        self.assertIn("20 × 8 px",opts[1]["reading"])
        self.assertEqual({o["target"] for o in opts[0]["targets"]},{"A1","B2"})
        self.assertFalse(result["assessment"]["bindings"])
        self.assertFalse(consult(EXAMS,image)["assessment"]["binding_options"])

    def test_separate_headers_never_mix_files(self):
        text="病例号 C01，检查日期 2026-01-01。"+"无关句。"*60+"甲状腺左叶结节，目标号 T5，12×7 mm。"
        r=consult([text,"目标号 T5，甲状腺左叶 10×8 mm。"])
        index=r["assessment"]["targets"]
        self.assertEqual(len(index["rows"][0]["refs"]),2)
        self.assertEqual(index["rows"][1]["day"],"")
        self.assertIn("暂不作差",index["changes"][0]["text"])
        self.assertFalse(r["blocked"],r["issues"])
