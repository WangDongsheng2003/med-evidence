from contextlib import closing
import unittest

from med_evidence.benchmark import QUESTIONS, SECTIONS
from med_evidence.index import Index, terms


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.index = self.enterContext(closing(Index(SECTIONS)))

    def test_demo(self):
        for query, correct in QUESTIONS:
            with self.subTest(query=query):
                hits = self.index.search(query, 1)
                self.assertEqual([m.key for m in hits], [correct] if correct else [])

    def test_normalization(self):
        self.assertEqual(list(terms("像素间距 ＣＴ 3")), ["像素", "素间", "间距", "ct", "3"])
        self.assertEqual(list(terms("图，像")), [])
        self.assertEqual(list(terms("像素间距 ＣＴ 3", bilingual=False)), ["ct", "3"])

    def test_fts_operators_are_plain_words(self):
        self.assertEqual(self.index.search('NEAR OR " * ? -'), [])
        self.assertEqual(self.index.search("掩膜尺寸"), self.index.search('"掩膜尺寸"'))

    def test_empty_corpus(self):
        with closing(Index([])) as empty:
            self.assertEqual(empty.search("CT"), [])

    def test_limits(self):
        for query, count in [(" ", 1), ("x" * 401, 1), ("CT", False), ("CT", 21)]:
            with self.subTest(query=query, count=count), self.assertRaises(ValueError):
                self.index.search(query, count)

    def test_stable_ranking(self):
        with closing(Index([("X", "检查"), ("A", "检查")])) as index:
            self.assertEqual([m.key for m in index.search("检查")], ["X", "A"])
