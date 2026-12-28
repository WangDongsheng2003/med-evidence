import unittest
from threading import Event
from med_evidence import case_metrics as metrics


def records(now, old):
    return [dict(id="E1.1",tool="note",text=now),dict(id="E2.1",tool="previous",text=old)]


class ClinicalTests(unittest.TestCase):
    def test_history_and_values(self):
        data = metrics.clinical(records("检验日期 2026-05-01。主诉：模拟资料。TSH 2.40 mIU/L，FT4 16 pmol/L",
                                       "检验日期 2026-02-01。TSH 1.90 mIU/L，FT4 <12 pmol/L"))
        self.assertEqual(data["history"][0]["refs"],["E1.1"])
        self.assertIn("差值 +0.50 mIU/L",data["lines"][0]["text"])
        self.assertEqual(data["lines"][0]["refs"],["E1.1","E2.1"])
        self.assertNotIn("差值",data["lines"][1]["text"])
        self.assertIn("不等号",data["alerts"][0]["text"])

    def test_no_deltas_for_ambiguous_inputs(self):
        for current in ("TSH 4 mIU/L","检查 2026-02-31，TSH 4 mIU/L",
                        "检验 2026-05-01，TSH 4 IU/L","检验 2026-05-01，TSH 4",
                        "检验 2026-05-01，TSH 4 mIU/L，TSH 5 mIU/L",
                        "检验 2025-01-01，TSH 4 mIU/L","检验 2026-01-01，TSH 4 mIU/L"):
            result = metrics.clinical(records(current,"检验 2026-01-01，TSH 3 mIU/L"))
            self.assertNotIn("差值",str(result["lines"]))
            self.assertTrue(result["alerts"])
        self.assertFalse(metrics.LAB.search("TSH 0.5-4.5 mIU/L"))
        self.assertFalse(metrics.LAB.search("TSH 5e-3 mIU/L"))

    def test_missing_labels_are_not_zero_and_refs_must_resolve(self):
        before = dict(tool="anatomy",prior=True,values={"A":8,"B":5},ref="E2.1",resolution=3)
        now = dict(tool="anatomy",values={"A":7,"C":6},ref="E1.1",resolution=3)
        rows = metrics.compare([before,now])
        self.assertEqual(len(rows),2)
        self.assertIn("差值 -1.000",rows[0]["text"])
        self.assertIn("未将缺失值",rows[1]["text"])
        self.assertFalse(metrics.check_sources(rows,[{"id":now["ref"]}]))
        self.assertTrue(metrics.check_sources(rows,records("","")))
        self.assertNotIn("差值",str(metrics.compare([before,dict(now,resolution=6)])))

    def test_date_from_another_document_cannot_enable_subtraction(self):
        rows=records("检验日期 2026-04-01","检验日期 2025-04-01，TSH 2 mIU/L")
        rows.append(dict(id="E3.1",tool="document",text="TSH 5 mIU/L"))
        self.assertNotIn("差值",str(metrics.clinical(rows)["lines"]))
        rows[-1]["id"]="E1.2"
        rows[-1]["tool"]="note"
        result=metrics.clinical(rows)["lines"][0]
        self.assertIn("差值 +3 mIU/L",result["text"])
        self.assertIn("E1.1",result["refs"])

    def test_qc_rejects_inverted_dates_and_unpaired_record(self):
        try:
            from med_evidence import mdt
        except ImportError:
            self.skipTest("requires API dependencies")
        sources=[dict(role="clinical",tool=r["tool"],text=r["text"]) for r in
                 records("检验日期 2025-01-01，CRP 2 mg/L","检验日期 2026-01-01，CRP 3 mg/L")]
        args=dict(question="核对检验资料",team=["clinical","qc"])
        with self.assertRaises(ValueError):
            mdt.Consultation(**args,sources=sources[1:])
        result=mdt.conference(mdt.Consultation(**args,sources=sources),lambda _:None,Event(),None)
        self.assertTrue(result["blocked"])
        self.assertIn("日期顺序冲突",result["report"])
        self.assertNotIn("差值 -1",result["report"])
