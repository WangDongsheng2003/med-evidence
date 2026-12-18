from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from med_evidence import library
from med_evidence.__main__ import main
from med_evidence.evaluation import evaluate
from med_evidence.vectors import LocalEncoder, VectorSearch, embed

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ToyEncoder:
    """Fixed geometry for testing ranking and persistence without model weights."""
    key = "test-v1"

    def __init__(self):
        self.calls = []

    def encode(self, text):
        self.calls.append(text)
        if "PixelSpacing" in text:
            return [3, 4]
        if "掩膜" in text or text == "蒙版":
            return [0, 2]
        return [100, 0]


class VectorTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "index.db"
        self.source = self.root / "pdf"
        self.source.mkdir()
        self.pdf = self.source / "manual.pdf"
        self.pdf.write_bytes((EXAMPLES / self.pdf.name).read_bytes())
        self.encoder = ToyEncoder()
        library.sync(self.db, self.source)

    def hits(self, text="蒙版", k=3, threshold=None):
        search = VectorSearch(self.encoder, threshold)
        return library.query(self.db, text, k, search=search)["hits"]

    def test_cosine_ranking_cutoff_and_citation(self):
        result = embed(self.db, self.encoder)
        self.assertEqual((result["encoded"], result["dimension"]), (3, 2))
        hits = self.hits()
        self.assertEqual([h["page"] for h in hits], [3, 2, 1])
        self.assertAlmostEqual(hits[1]["score"], 0.8)
        self.assertEqual(self.hits(k=1), hits[:1])
        self.assertEqual(self.hits(threshold=0.9), hits[:1])
        self.assertIn("掩膜", library.show(self.db, hits[0]["evidence_id"])["text"])
        self.assertEqual(library.query(self.db, "蒙版")["hits"], [])

    def test_incremental_changes_and_removal(self):
        embed(self.db, self.encoder)
        self.encoder.calls.clear()
        self.assertEqual(embed(self.db, self.encoder)["reused"], 3)
        self.assertEqual(self.encoder.calls, [])
        other = self.source / "second.pdf"
        other.write_bytes(self.pdf.read_bytes() + b"\n")
        library.sync(self.db, self.source)
        with self.assertRaisesRegex(ValueError, "embed"):
            self.hits()
        result = embed(self.db, self.encoder)
        self.assertEqual((result["encoded"], result["reused"]), (3, 3))
        self.assertEqual([h["sources"][0] for h in self.hits(k=2)], ["manual.pdf", "second.pdf"])
        self.pdf.unlink()
        library.sync(self.db, self.source)
        self.assertEqual(self.hits()[0]["sources"], ["second.pdf"])
        with library._snapshot(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM embeddings").fetchone()[0], 3)

    def test_model_and_chunk_changes_require_new_vectors(self):
        embed(self.db, self.encoder)
        self.encoder.key = "test-v2"
        with self.assertRaisesRegex(ValueError, "embed"):
            self.hits()
        self.assertEqual(embed(self.db, self.encoder)["encoded"], 3)
        library.sync(self.db, self.source, chunk_size=60)
        with self.assertRaisesRegex(ValueError, "embed"):
            self.hits()
        self.assertGreater(embed(self.db, self.encoder)["encoded"], 3)

    def test_failed_replacement_rolls_back(self):
        embed(self.db, self.encoder)
        for invalid in ([], [0, 0], [1], [float("nan"), 1], [1, float("inf")]):
            replacement = ToyEncoder()
            replacement.key = "broken"
            replacement.encode = lambda text: invalid if "PixelSpacing" in text else [1, 2]
            with self.assertRaises(ValueError):
                embed(self.db, replacement)
            self.assertEqual(self.hits()[0]["page"], 3)

    def test_query_and_evaluation_share_the_same_ranking(self):
        embed(self.db, self.encoder)
        dataset = self.root / "questions.json"
        documents = json.loads((EXAMPLES / "evaluation.json").read_text(encoding="utf-8"))["documents"]
        cases = [dict(query="蒙版", relevant={"manual.pdf": [3]}),
                 dict(query="PixelSpacing", relevant={})]
        dataset.write_text(json.dumps(dict(documents=documents, cases=cases)), encoding="utf-8")
        report = evaluate(self.db, dataset, 1, search=VectorSearch(self.encoder))
        self.assertEqual(report["cases"][0]["ranked"], ["manual.pdf#3"])
        self.assertEqual(report["metrics"]["empty_rate"], 0)

    def test_cli_routing(self):
        def command(*args):
            output = StringIO()
            with patch("sys.argv", ["med_evidence", *args, "--db", str(self.db)]), redirect_stdout(output):
                main()
            return json.loads(output.getvalue())

        with patch("med_evidence.__main__.LocalEncoder", return_value=self.encoder):
            model = ("--model-dir", "test")
            self.assertEqual(command("embed", *model)["encoded"], 3)
            self.assertEqual(command("query", "蒙版")["hits"], [])
            result = command("query", "蒙版", *model, "--min-score", "0.9")
            self.assertEqual([hit["page"] for hit in result["hits"]], [3])
            metrics = command("evaluate", str(EXAMPLES / "evaluation.json"), *model)
            self.assertEqual(metrics["method"], "cosine")
            self.assertEqual(metrics["model"], result["model"])
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                command("query", "蒙版", "--min-score", "0.8")

    def test_threshold_can_leave_no_results(self):
        embed(self.db, self.encoder)
        self.encoder.encode = lambda text: [-1, -1]
        self.assertEqual(self.hits(threshold=0), [])
        self.assertEqual(len(self.hits()), 3)
        self.encoder.encode = lambda text: [1, 2, 3]
        with self.assertRaisesRegex(ValueError, "维度"):
            self.hits()

    def test_validation_and_missing_files(self):
        missing = self.root / "missing.db"
        with self.assertRaisesRegex(ValueError, "sync"):
            embed(missing, self.encoder)
        self.assertFalse(missing.exists())
        with self.assertRaisesRegex(ValueError, "model.onnx"):
            LocalEncoder(self.root)
        with self.assertRaisesRegex(ValueError, "embed"):
            self.hits()
        for threshold in (-1.1, 1.1, float("nan")):
            with self.assertRaises(ValueError):
                self.hits(threshold=threshold)
        for text, k in [("", 1), ("a", 0), ("b", 21)]:
            with self.assertRaises(ValueError):
                self.hits(text, k)
