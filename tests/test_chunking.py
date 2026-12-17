import unittest

from med_evidence.manual import spans


class DecimalChunkTests(unittest.TestCase):
    def test_decimal_point_is_not_a_sentence_end(self):
        text = "行列间距为0.5毫米，核对。"
        self.assertEqual([text[a:b] for a, b in spans(text, 10)],
                         ["行列间距为0.5毫米", "，核对。"])

    def test_limit_at_each_position_inside_decimal(self):
        for value in ("0.5", "97.85", "0.001"):
            for offset in range(1, len(value)):
                with self.subTest(number=value, offset=offset):
                    prefix = "测" * (400 - offset)
                    text = prefix + value + "毫米"
                    self.assertEqual(list(spans(text)),
                                     [(0, len(prefix)), (len(prefix), len(text))])

    def test_period_after_number_remains_a_boundary(self):
        text = "Scan 1. Check units."
        self.assertEqual(next(spans(text, 10)), (0, 7))

    def test_preserve_sentence_break_before_decimal(self):
        text = "测量已完成。值为0.51毫米。"
        self.assertEqual(next(spans(text, 10)), (0, 6))

    def test_oversized_decimal_still_makes_progress(self):
        text = "0.123456789"
        self.assertEqual(list(spans(text, 4)), [(0, 4), (4, 8), (8, 11)])
