from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import pymupdf
from fastapi.testclient import TestClient

from med_evidence import report_tools as reports
from med_evidence.api import create_app


NOW = "右叶上极实性低回声结节，约1.2×0.8×0.6 cm，边界清晰，形态规则，C-TIRADS 3类。\n左叶中部囊实性结节，约8×5毫米。"
OLD = "左叶中部囊实性结节，约0.8×0.5cm。\n右叶上极低回声结节，约10mm×7mm×5mm。"


class ReportToolsTests(unittest.TestCase):
    def test_extract_and_keep_source(self):
        result = reports.run(NOW, "", "check_report")["current"]
        a, b = result["rows"]
        self.assertEqual(a["dimensions_mm"], [12, 8, 6])
        self.assertEqual(a["recorded_grade"], "C-TIRADS 3")
        self.assertEqual(a["level"], "上极")
        self.assertIn(a["quote"], NOW)
        self.assertEqual(b["line"], 2)
        self.assertEqual(b["composition"], "囊实性")
        self.assertEqual(b["recorded_grade"], "")
        self.assertEqual(result["checks"][0]["missing"], [])
        self.assertIn("边界", result["checks"][1]["missing"])

    def test_negation_and_other_anatomy(self):
        result = reports.extract_nodules("右叶未见明显结节。左叶无结节。左侧颈部淋巴结节 8×6mm。右叶大小20×30mm。")
        self.assertEqual(result["rows"], [])
        self.assertTrue(result["alerts"])

    def test_ambiguous_and_incomplete_values_not_used(self):
        for line in ["右叶结节 4×6", "右叶结节约 0×4mm", "右叶结节 5×6mm，另有8×3mm",
                     "双侧叶多发结节 5×8mm", "左叶结节上次约 7×5mm", "右叶结节 4×5×6×7mm",
                     "右叶结节 6×8mm，原10mm", "右叶大小23×18mm，可见结节", "右叶结节约6-8mm"]:
            with self.subTest(line=line):
                row = reports.extract_nodules(line)["rows"][0]
                self.assertIsNone(row["maximum_mm"])
                self.assertTrue(row["warnings"])

    def test_no_automatic_matching_and_no_cross_side(self):
        data = reports.run(NOW, OLD, "compare_reports")
        self.assertEqual(data["comparisons"], [])
        for pairs in [[(1, 1)], [(1, 2), (1, 2)], [(3, 1)], [(0, 2)]]:
            with self.assertRaises(ValueError):
                reports.run(NOW, OLD, "compare_reports", pairs)
        data = reports.run(NOW, OLD, "compare_reports", [(1, 2), (2, 1)])
        self.assertEqual([x["delta_mm"] for x in data["comparisons"]], [2, 0])
        data = reports.run("右叶结节约4.1mm", "右叶结节约0.42cm", "compare_reports", [(1,1)])
        self.assertEqual(data["comparisons"][0]["delta_mm"], -0.1)

    def test_only_allow_valid_model_calls(self):
        complete = Mock(return_value='{"tool":"compare_reports"}')
        self.assertEqual(reports.select_tool("对比两次", complete), "compare_reports")
        self.assertIn("compare_reports", complete.call_args.args[1]["properties"]["tool"]["enum"])
        for invalid in ["{}", '{"tool":"delete"}', '{"tool":"check_report","path":"a"}',
                        '{"tool":[]}', '{"tool":"check_report","tool":"check_report"}']:
            with self.assertRaises(ValueError):
                reports.select_tool("整理结果", Mock(return_value=invalid))

    def test_pdf_without_text_and_regular_text(self):
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            with self.assertRaises(ValueError):
                reports.read_document(pdf.tobytes())
            page.insert_text((40, 60), "Right 5 x 3 mm")
            self.assertIn("Right", reports.read_document(pdf.tobytes()))
        self.assertEqual(reports.read_document(NOW.encode("utf-8-sig")), NOW)
        with self.assertRaises(ValueError):
            reports.read_document(b"\x00abc")

    def test_endpoint_operates_without_weights_or_index(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with TestClient(create_app(root/"db", root/"none")) as client:
                response = client.post("/reports/import", files={"file": ("text.txt", NOW.encode())})
                self.assertEqual(response.json()["text"], NOW)
                payload = dict(current=NOW, previous=OLD, tool="compare_reports", pairs=[[1,2]])
                result = client.post("/reports/run", json=payload)
                self.assertEqual(result.json()["comparisons"][0]["delta_mm"], 2)
                self.assertEqual(result.headers["cache-control"], "no-store")
                for pair in [[True,2], [1,1], ["1",2]]:
                    bad = client.post("/reports/run", json=dict(payload,pairs=[pair]))
                    self.assertEqual(bad.status_code, 422)
                    self.assertNotIn(NOW, bad.text)
            self.assertFalse(list(root.iterdir()))
