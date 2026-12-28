from contextlib import closing
import json
from math import log2
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import pymupdf

from med_evidence import library, manual, multisearch, retrieval_benchmark as benchmark
from med_evidence.index import search_index


class TestBoundaries(unittest.TestCase):
    def test_sections_keep_offsets_and_do_not_overlap_across_headings(self):
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            for i, text in enumerate(("Chapter 1 Notes", "First paragraph.", "1.2 mm", "Section 2 Results",
                                      "Measured area 13.75 units.", "Another sample.")):
                page.insert_text((40, 40 + i * 30), text)
            original = page.get_text()
            pdf.new_page()
            raw = pdf.tobytes()
        pieces, empty = manual.extract_passages(raw, "a"*64, 48, 6, reading_order="structured")
        self.assertEqual(empty, [2])
        cut = original.index("Section 2")
        self.assertTrue(any(p.start == cut for p in pieces.values()))
        self.assertTrue(any("13.75" in p.text for p in pieces.values()))
        self.assertFalse(any(p.start == original.index("1.2 mm") for p in pieces.values()))
        self.assertTrue(all(p.end <= cut or p.start >= cut for p in pieces.values()))
        for p in pieces.values():
            self.assertEqual(p.text, original[p.start:p.end])
            self.assertLessEqual(len(p.text), 48)
        for i, char in enumerate(original):
            if not char.isspace():
                self.assertTrue(any(p.start <= i < p.end for p in pieces.values()))

    def test_chapter_and_paragraph_preference(self):
        class Page:
            def get_text(self, mode, sort):
                return [(0,0,0,0,"无对应文字",0,0), (0,0,0,0,"测试段落一。\n",1,0)]
        text = "测试段落一。\n短。\n下一段记录较长。\n第二章 新章\n正文"
        cuts = list(manual.structured_spans(Page(), text, 12, 1))
        self.assertEqual(cuts[0], (0, 7))
        self.assertIn(text.index("第二章"), [a for a,b in cuts])


class TestBenchmark(unittest.TestCase):
    def test_ndcg_preserves_duplicate_ranks(self):
        self.assertIsNone(benchmark.ndcg(set(), ["p"], 1))
        self.assertEqual(benchmark.ndcg({"p"}, ["wrong", "p"], 1), 0)
        self.assertAlmostEqual(benchmark.ndcg({"a","b"}, ["a","a","b"], 3), 1.5 / (1 + 1/log2(3)))
        self.assertEqual(benchmark.ndcg({"a","b"}, ["a"], 1), 1)

    def test_audit_distinguishes_excerpt_page_and_payload(self):
        item = dict(text="one two", sha256="abc", page=1)
        result = dict(citations=[item, dict(item, text="changed")])
        checks = benchmark.audit(result, [item], {"abc":"doc"}, {"doc#1"}, {"doc#1":"absent"})
        self.assertEqual(checks, dict(cited=2, intact=1, correct_page=1, correct=0))
        self.assertIsNone(benchmark.ratio(0,0))

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / "index.db"
        for i, text in enumerate(("Synthetic reference record.", "Synthetic separate record.")):
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((40,50), text)
                pdf.save(self.root / f"private{i}.pdf")
        library.sync(self.db, self.root, reading_order="structured")
        self.docs = {d["document"]: d["sha256"] for d in library.documents(self.db)["files"]}
        self.labels = self.root / "labels.json"
        self.labels.write_text(json.dumps(dict(documents=self.docs, cases=[
            dict(query="Synthetic reference", relevant={"private0.pdf":[1]},
                 anchors={"private0.pdf#1":"reference"}),
            dict(query="nonexistent", relevant={})])), encoding="utf-8")

    def test_scoped_rewrites_never_add_outside_sources(self):
        with library._snapshot(self.db) as db:
            hits = multisearch.expanded_search(db, "请问 Synthetic reference", 3,
                                               scope=json.dumps([self.docs["private1.pdf"]]))
            self.assertEqual(len(hits), 1)
            self.assertEqual(library._quote(db, hits[0].key)["sha256"], self.docs["private1.pdf"])
            self.assertEqual(multisearch.expanded_search(db, "请问 Synthetic", 3, scope="[]"), [])
            with self.assertRaises(ValueError):
                multisearch.expanded_search(db, "abc", 21)

    def test_report_is_private_and_inference_releases_catalog(self):
        def generate(messages):
            with closing(sqlite3.connect(self.db, timeout=.1)) as editable, editable:
                editable.execute("CREATE TABLE concurrent_update(value)")
            return '{"sources":[1]}'
        report = benchmark.compare(self.db, [self.labels], {"test":(search_index, True)}, generate=generate)
        stats = report["methods"]["test"]["total"]
        self.assertEqual((stats["correct_refusals"], stats["correct"], stats["citation_accuracy"]), (1, 1, 1))
        self.assertEqual(stats["ndcg"], 1)
        self.assertNotIn("Synthetic", json.dumps(report))
        self.assertNotIn(".pdf", json.dumps(report))
        self.assertEqual(stats["n"], 2)

    def test_inference_error_is_neither_refusal_nor_correct_citation(self):
        def generate(messages):
            raise TimeoutError
        report = benchmark.compare(self.db, [self.labels], {"test":(search_index,True)},
                                   generate=generate, workbench=True)
        self.assertEqual(report["mode"], "workbench_single")
        stats = report["methods"]["test"]["total"]
        self.assertEqual(stats["errors"], 1)
        self.assertEqual(stats["correct_refusals"], 1)
        self.assertIsNone(stats["citation_accuracy"])
