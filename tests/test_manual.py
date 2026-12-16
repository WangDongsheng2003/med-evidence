import unittest
from pathlib import Path
import pymupdf
from med_evidence.manual import Manual, load, spans

FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "manual.pdf"


class ManualTests(unittest.TestCase):
    def test_pages(self):
        manual = load(FIXTURE)
        self.addCleanup(manual.close)
        for q, page in [("测量输出字段", 1), ("缺少像素间距", 2),
                        ("pixelspacing", 2), ("图像尺寸不匹配", 3)]:
            with self.subTest(query=q):
                hit = manual.search(q, 1)["hits"][0]
                self.assertEqual(hit["page"], page)
                quote = manual.open(hit["evidence_id"])
                self.assertIn(q.casefold(), quote["text"].casefold())
                self.assertEqual(quote["sha256"], manual.version)
        self.assertEqual(manual.search("费用报销")["hits"], [])

    def test_versions_and_fake_id(self):
        a = load(FIXTURE)
        self.addCleanup(a.close)
        key = a.search("像素间距")["hits"][0]["evidence_id"]
        b = Manual(FIXTURE.read_bytes() + b"\n", FIXTURE.name)
        self.addCleanup(b.close)
        for invalid in (key, "missing", [], None):
            with self.assertRaises(ValueError):
                b.open(invalid)

    def test_blank_and_long_pages(self):
        with pymupdf.open() as pdf:
            pdf.new_page()
            page = pdf.new_page()
            for i in range(1, 45):
                page.insert_text((24, i * 16), "Test paragraph about image data.")
            page.insert_text((24, 760), "LastMarker")
            manual = Manual(pdf.tobytes(), "test.pdf")
            self.addCleanup(manual.close)
        result = manual.search("LastMarker")
        self.assertEqual(result["pages_without_text"], [1])
        passage = manual.open(result["hits"][0]["evidence_id"])
        self.assertEqual(passage["page"], 2)
        self.assertGreater(passage["start"], 400)
        self.assertIn("LastMarker", passage["text"])

    def test_chunks(self):
        text = "测" * 245 + "。" + "量" * 850
        chunks = [text[a:b] for a, b in spans(text)]
        self.assertEqual("".join(chunks), text)
        self.assertTrue(all(len(chunk) <= 400 for chunk in chunks))
        self.assertEqual(len(chunks[0]), 246)
