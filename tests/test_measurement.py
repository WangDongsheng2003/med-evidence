from contextlib import redirect_stdout
from io import StringIO
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pymupdf

from med_evidence import library, measurement
from med_evidence.__main__ import main
from med_evidence.index import search_index

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
MASK = EXAMPLES / "mask.png"


def select_all(messages, schema):
    data = json.loads(messages[1]["content"])
    items = data["opened"] or data["unread"]
    tool = "answer" if data["opened"] else "read"
    return json.dumps(dict(tool=tool, sources=[item["id"] for item in items]))


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "index.sqlite3"

    def png(self, pixels):
        path = self.root / "sample.png"
        mask = pymupdf.Pixmap(pymupdf.csGRAY, 3, 2, bytes(pixels), False)
        path.write_bytes(mask.tobytes("png"))
        return path

    def test_known_square(self):
        facts = measurement.measure(MASK, [32, 32], [0.5, 0.5])
        self.assertEqual(facts["mask_sha256"], hashlib.sha256(MASK.read_bytes()).hexdigest())
        self.assertEqual(facts["foreground_pixels"], 100)
        self.assertEqual(facts["area_mm2"], 25)

    def test_non_rectangular_and_unequal_spacing(self):
        path = self.png([255, 0, 255, 0, 255, 0])
        facts = measurement.measure(path, [2, 3], [0.2, 0.5])
        self.assertEqual(facts["foreground_pixels"], 3)
        self.assertEqual(facts["area_mm2"], 0.3)
        swapped = measurement.measure(path, [3, 2], [0.2, 0.5])
        self.assertEqual(swapped["rule"], "size_mismatch")
        self.assertEqual(swapped["spacing_mm"], [0.2, 0.5])
        self.assertIsNone(swapped["area_mm2"])

    def test_zero_is_distinct_from_unavailable(self):
        path = self.png([0] * 6)
        self.assertEqual(measurement.measure(path, [2, 3], [1, 1])["area_mm2"], 0)
        self.assertIsNone(measurement.measure(path, [2, 3])["area_mm2"])

    def test_invalid_spacing_never_emits_nonfinite_json(self):
        for v in [0, -1, float("nan"), float("inf"), True, "1"]:
            facts = measurement.measure(MASK, [32, 32], [1, v])
            self.assertEqual(facts["rule"], "invalid_spacing")
            self.assertIsNone(facts["area_mm2"])
            json.dumps(facts, allow_nan=False)
        for v in (1e300, 1e-300):
            with self.assertRaises(ValueError):
                measurement.measure(MASK, [32, 32], [v, v])

    def test_invalid_geometry(self):
        for shape in (None, [1], [0, 2], [True, 2], [2.0, 3]):
            with self.assertRaises(ValueError):
                measurement.measure(MASK, shape)

    def test_reject_nonbinary_color_and_damaged_input(self):
        path = self.png([0, 255, 0, 128, 0, 0])
        rgb = pymupdf.Pixmap(pymupdf.csRGB, 1, 1, bytes(3), False)
        for data in [path.read_bytes(), rgb.tobytes("png"), b"abc", MASK.read_bytes()[:-1],
                     MASK.read_bytes()[:47] + b"abc" + MASK.read_bytes()[50:]]:
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                measurement.measure(path, [2, 3])

    def test_explanation_matches_current_rule_and_replays(self):
        library.sync(self.db, EXAMPLES, chunk_size=60, overlap=10)
        for size, spacing, page in [(32, None, 2), (32, [0, 1], 2), (32, [1, 2], 1), (64, [1, 1], 3)]:
            facts = measurement.measure(MASK, [size, size], spacing)
            result = measurement.explain(self.db, facts, select_all)
            self.assertEqual(result["measurement"], facts)
            self.assertEqual(result["steps"], 4)
            self.assertEqual([t["tool"] for t in result["trace"]], ["measure", "search", "read", "answer"])
            self.assertEqual([c["page"] for c in result["citations"]], [page])
            ref = result["citations"][0]
            self.assertEqual(dict(id=ref["id"], **library.show(self.db, ref["evidence_id"])), ref)
            self.assertEqual(result["trace"][-1]["accepted"], [ref["id"]])

    def test_manual_example_cannot_override_actual_measurement(self):
        library.sync(self.db, EXAMPLES)
        facts = measurement.measure(MASK, [32, 32], [1, 2])

        def check_request(messages, schema):
            self.assertNotIn(facts["mask_sha256"], str(messages))
            self.assertNotIn(str(MASK), str(messages))
            return select_all(messages, schema)

        result = measurement.explain(self.db, facts, check_request)
        self.assertEqual(result["measurement"]["area_mm2"], 200)
        self.assertIn("乘以", result["answer"])
        self.assertNotIn("25", result["answer"])

    def test_wrong_page_shares_keywords_but_is_rejected(self):
        library.sync(self.db, EXAMPLES)
        facts = measurement.measure(MASK, [32, 32])

        def wrong_page(db, query, k):
            return search_index(db, "面积等于前景像素数乘以行间距和列间距", 1)

        result = measurement.explain(self.db, facts, select_all, search=wrong_page)
        self.assertEqual(result["reason"], "rule_not_found")
        self.assertEqual(result["trace"][-1]["accepted"], [])
        self.assertEqual(result["citations"], [])
        self.assertEqual(result["measurement"]["foreground_pixels"], 100)

    def test_no_manual_preserves_measurement_without_model(self):
        facts = measurement.measure(MASK, [32, 32], [1, 2])
        for reason in ("missing_index", "no_hits"):
            if reason == "no_hits":
                library.sync(self.db, self.root)
            result = measurement.explain(self.db, facts, self.fail)
            self.assertEqual(result["reason"], reason)
            self.assertEqual(result["citations"], [])
            self.assertEqual(result["measurement"], facts)

    def test_cli_default_does_not_load_model_or_index(self):
        args = ["med_evidence", "measure", str(MASK), "--shape", "32", "32"]
        with patch("sys.argv", args), patch("med_evidence.qa.LocalChat") as chat, redirect_stdout(StringIO()) as out:
            main()
        chat.assert_not_called()
        result = json.loads(out.getvalue())
        self.assertEqual(result["measurement"]["rule"], "missing_spacing")
        self.assertNotIn("answer", result)

    def test_agent_cannot_invent_a_measurement_or_an_unopened_source(self):
        library.sync(self.db, EXAMPLES)
        facts = measurement.measure(MASK, [32, 32])
        for output in (dict(tool="measure", sources=[], area_mm2=25), dict(tool="read", sources=[99])):
            result = measurement.explain(self.db, facts, lambda *_: json.dumps(output))
            self.assertEqual(result["status"], "abstained")
            self.assertEqual(result["citations"], [])
            self.assertIsNone(result["measurement"]["area_mm2"])

    def test_cli_explain(self):
        library.sync(self.db, EXAMPLES)
        args = ["med_evidence", "measure", str(MASK), "--shape", "64", "64", "--spacing", "1", "1",
                "--explain", "--db", str(self.db)]
        read_mask = measurement._read_mask

        def decode(path):
            # The Windows runtime must be reserved before PNG decoding.
            chat.assert_called_once()
            return read_mask(path)

        with (patch("sys.argv", args), patch("med_evidence.qa.LocalChat") as chat,
              patch.object(measurement, "_read_mask", decode), redirect_stdout(StringIO()) as out):
            chat.return_value.complete.side_effect = select_all
            main()
        result = json.loads(out.getvalue())
        self.assertEqual(result["measurement"]["rule"], "size_mismatch")
        self.assertEqual(result["citations"][0]["page"], 3)
