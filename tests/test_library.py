from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pymupdf

from med_evidence import library
from med_evidence.manual import load

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "manual.pdf"


def write_pdf(path, text):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 60), text)
        path.write_bytes(pdf.tobytes())


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "手册"
        self.root.mkdir()
        self.db = self.root.parent / "local" / "library.sqlite3"
        self.a = self.root / "a.pdf"
        self.b = self.root / "b.PDF"

    def sync(self, **options):
        return library.sync(self.db, self.root, **options)

    def hits(self, query, k=3):
        return library.query(self.db, query, k)["hits"]

    def test_native_column_order_and_offsets(self):
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            for x, prefix in ((40, "left"), (310, "right")):
                page.insert_text((x, 50), prefix + "first")
                page.insert_text((x, 110), prefix + "last")
            self.a.write_bytes(pdf.tobytes())
        self.sync()
        self.assertTrue(self.sync(reading_order="native")["rebuilt"])
        self.assertEqual(library.documents(self.db)["reading_order"], "native")
        hit, = self.hits("leftfirst")
        quote = library.show(self.db, hit["evidence_id"])
        self.assertEqual(quote["page"], 1)
        self.assertEqual(quote["text"].split(), ["leftfirst", "leftlast", "rightfirst", "rightlast"])
        self.assertEqual(quote["end"] - quote["start"], len(quote["text"]))
        self.assertEqual(self.sync(reading_order="native")["parsed"], 0)
        self.assertTrue(self.sync()["rebuilt"])

    def test_old_visual_snapshot_migrates_without_reindexing(self):
        write_pdf(self.a, "original")
        self.sync()
        before = library.documents(self.db)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("ALTER TABLE med_evidence_v1 RENAME TO previous_config")
            db.execute("CREATE TABLE med_evidence_v1 AS SELECT root, chunk_size, overlap FROM previous_config")
            db.execute("DROP TABLE previous_config")
        self.assertEqual(library.documents(self.db), before)
        self.assertEqual(self.sync()["parsed"], 0)
        self.assertEqual(library.documents(self.db), before)
        with self.assertRaises(ValueError):
            self.sync(reading_order="wrong")
        self.assertTrue(self.sync(reading_order="native")["rebuilt"])

    def test_global_ranking_and_reuse(self):
        write_pdf(self.a, "common alpha beta gamma delta")
        write_pdf(self.b, "common common common")
        (self.root / "note.txt").write_text("common")
        first = self.sync()
        self.assertEqual((first["added"], first["parsed"]), (2, 2))
        with patch.object(library, "extract_passages", side_effect=AssertionError):
            repeat = self.sync()
            self.assertEqual((repeat["parsed"], repeat["reused"]), (0, 2))
            self.assertEqual(len(self.hits("common")), 2)
            self.assertEqual(self.hits("common", 1)[0]["sources"], [self.b.name])
            self.assertEqual(self.hits("absent"), [])

    def test_update_removes_only_obsolete_content(self):
        write_pdf(self.a, "original")
        write_pdf(self.b, "stable")
        self.sync()
        key = self.hits("original")[0]["evidence_id"]
        stable = self.hits("stable")[0]["evidence_id"]
        write_pdf(self.a, "revised")
        with patch.object(library, "extract_passages", wraps=library.extract_passages) as parse:
            result = self.sync()
            parse.assert_called_once()
            self.assertEqual(parse.call_args.args[0], self.a.read_bytes())
        self.assertEqual((result["updated"], result["unchanged"]), (1, 1))
        self.assertEqual(self.hits("original"), [])
        self.assertEqual(self.hits("stable")[0]["evidence_id"], stable)
        self.assertEqual(len(self.hits("revised")), 1)
        with self.assertRaisesRegex(ValueError, "版本"):
            library.show(self.db, key)

    def test_aliases_rename_and_last_source_removal(self):
        write_pdf(self.a, "alpha")
        self.b.write_bytes(self.a.read_bytes())
        result = self.sync()
        self.assertEqual((result["files"], result["unique"], result["parsed"]), (2, 1, 1))
        hit, = self.hits("alpha")
        self.assertEqual(hit["sources"], [self.a.name, self.b.name])
        key = hit["evidence_id"]
        self.a.unlink()
        renamed = self.b.rename(self.root / "副本.pdf")
        self.assertEqual(self.sync()["parsed"], 0)
        self.assertEqual(library.show(self.db, key)["sources"], [renamed.name])
        renamed.unlink()
        self.assertEqual(self.sync()["removed"], 1)
        self.assertEqual(self.hits("alpha"), [])
        with self.assertRaises(ValueError):
            library.show(self.db, key)

    def test_chunk_settings_match_single_file_and_invalidate_old_chunks(self):
        self.a.write_bytes(FIXTURE.read_bytes())
        self.sync()
        key = self.hits("像素间距")[0]["evidence_id"]
        options = dict(chunk_size=60, overlap=10)
        result = self.sync(**options)
        self.assertTrue(result["rebuilt"])
        self.assertEqual(result["parsed"], 1)
        with self.assertRaises(ValueError):
            library.show(self.db, key)
        with closing(load(self.a, **options)) as manual:
            expected = manual.search("像素间距", 1)["hits"][0]["evidence_id"]
            self.assertEqual(self.hits("像素间距")[0]["evidence_id"], expected)
            self.assertEqual(library.show(self.db, expected)["text"], manual.open(expected)["text"])
        self.assertEqual(self.sync(**options)["parsed"], 0)
        self.assertTrue(self.sync(chunk_size=60, overlap=0)["rebuilt"])

    def test_failed_sync_rolls_back_all_changes(self):
        write_pdf(self.a, "original")
        self.sync()
        before = library.documents(self.db)
        write_pdf(self.a, "replacement")
        self.b.write_bytes(b"")
        for size in (400, 50):
            with self.assertRaisesRegex(ValueError, self.b.name):
                self.sync(chunk_size=size)
            self.assertEqual(library.documents(self.db), before)
            self.assertEqual(self.hits("replacement"), [])
            self.assertEqual(len(self.hits("original")), 1)

    def test_missing_or_different_directory_cannot_clear_snapshot(self):
        write_pdf(self.a, "alpha")
        self.sync()
        with self.assertRaises(ValueError):
            library.sync(self.db, self.root.parent)
        with self.assertRaises(FileNotFoundError):
            library.sync(self.db, self.root / "missing")
        with self.assertRaises(ValueError):
            self.sync(chunk_size=10, overlap=10)
        self.assertEqual(len(self.hits("alpha")), 1)

    def test_missing_and_unrelated_databases(self):
        with self.assertRaisesRegex(ValueError, "sync"):
            self.hits("test")
        self.assertFalse(self.db.exists())
        self.db.parent.mkdir()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE unrelated(id INTEGER)")
        before = self.db.read_bytes()
        with self.assertRaisesRegex(ValueError, "格式"):
            self.sync()
        self.assertEqual(self.db.read_bytes(), before)

    def test_command_line_persistence_without_source_pdf(self):
        def run(*args):
            output = subprocess.check_output(
                [sys.executable, "-X", "utf8", "-m", "med_evidence", *args, "--db", self.db],
                cwd=ROOT,
            )
            return json.loads(output)

        self.a.write_bytes(FIXTURE.read_bytes())
        self.assertEqual(run("sync", self.root)["parsed"], 1)
        self.a.unlink()
        self.assertEqual(run("list")["files"][0]["document"], self.a.name)
        result = run("query", "像素间距", "-k", "1")
        quote = run("show", result["hits"][0]["evidence_id"])
        self.assertEqual(quote["page"], 2)
        self.assertIn("像素间距", quote["text"])
        self.assertGreaterEqual(result["query_ms"], 0)
