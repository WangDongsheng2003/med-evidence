from contextlib import closing
import unittest

from med_evidence.index import Index
from med_evidence.manual import spans


class OverlapTests(unittest.TestCase):
    def test_keyword_at_boundary(self):
        text = "请核对像素间距是否有效。"
        for overlap, expected in [(0, []), (1, ["5"])]:
            with self.subTest(overlap=overlap):
                pieces = spans(text, limit=6, overlap=overlap)
                rows = [(str(a), text[a:b]) for a, b in pieces]
                with closing(Index(rows)) as index:
                    self.assertEqual([hit.key for hit in index.search("间距")], expected)

    def test_original_offsets_and_no_duplicate_tail(self):
        self.assertEqual(list(spans("abcdefghijkl", 6, overlap=1)),
                         [(0, 6), (5, 11), (10, 12)])
        self.assertEqual(list(spans("abcdef", 6, overlap=5)), [(0, 6)])
        self.assertEqual(list(spans("abcde", 3, overlap=2)), [(0, 3), (1, 4), (2, 5)])
        self.assertEqual(list(spans("", 6, overlap=1)), [])

    def test_invalid_sizes(self):
        for n, overlap in [(6, -1), (6, 6), (6, 7), (6, True), (6, 1.2), (0, 0)]:
            with self.subTest(n=n, overlap=overlap), self.assertRaises(ValueError):
                list(spans("abc", n, overlap=overlap))

    def test_whitespace_tail_and_long_decimal(self):
        self.assertEqual(list(spans("甲乙丙丁   ", 4, overlap=2)), [(0, 4)])
        text = "前缀0.123456789后缀"
        pieces = list(spans(text, 4, overlap=3))
        self.assertEqual(pieces[-1][1], len(text))
        self.assertTrue(all(b - a <= 4 for a, b in pieces))

    def test_never_repeat_an_old_boundary(self):
        text = "甲乙丙。丁戊己。庚辛壬。"
        pieces = list(spans(text, 6, overlap=4))
        self.assertEqual(pieces[0], (0, 4))
        self.assertEqual(pieces[-1][1], len(text))
        for (a, b), (c, d) in zip(pieces, pieces[1:]):
            self.assertTrue(a < c <= b < d)
            self.assertLessEqual(b - c, 4)
            self.assertLessEqual(d - c, 6)

    def test_overlap_cannot_split_a_decimal(self):
        for text in ("检查数值0.001是否有效", "值为97.85。请核对", "0.5毫米。间距0.5"):
            for n in range(5, 10):
                for overlap in range(n):
                    with self.subTest(text=text, n=n, overlap=overlap):
                        pieces = list(spans(text, n, overlap=overlap))
                        self.assertEqual(pieces[-1][1], len(text))
                        for a, b in pieces:
                            self.assertLessEqual(b - a, n)
                            for point in (a, b):
                                if 0 < point < len(text):
                                    self.assertFalse(
                                        text[point - 1] in "0123456789." and
                                        text[point] in "0123456789."
                                    )
