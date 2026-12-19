import unittest

from med_evidence import qa, support


def source(number, text, *, page=None, doc="one"):
    return dict(id=number, sha256=doc, page=page or number, evidence_id=f"ref-{number}",
                sources=[doc], text=text)


class FocusTests(unittest.TestCase):
    def test_complementary_pages_keep_original_order_and_ids(self):
        question = "alpha beta gamma delta epsilon zeta"
        citations = [source(3, "gamma delta epsilon zeta"), source(2, "alpha zeta"),
                     source(1, "alpha beta gamma")]
        original = qa._render(citations)
        result = qa.focus_answer(question, original)
        self.assertEqual(result["citations"], [citations[0], citations[2]])
        self.assertEqual(result["answer"], "[3] gamma delta epsilon zeta\n[1] alpha beta gamma")
        self.assertEqual(result["supplementary"], [
            dict(id=2, sources=["one"], page=2, evidence_id="ref-2")])
        self.assertEqual(len(original["citations"]), 3)

    def test_pages_are_document_scoped_and_fragments_stay_together(self):
        question = "alpha beta gamma delta epsilon"
        citations = [source(1, "alpha beta"), source(2, "gamma delta", page=1),
                     source(3, "alpha", page=1, doc="two"), source(4, "epsilon")]
        self.assertEqual(support.secondary_ids(question, citations), {3})

    def test_weak_or_near_tied_coverage_does_not_suppress_pages(self):
        for passage in ("alpha beta", "alpha beta gamma"):
            with self.subTest(passage=passage):
                result = qa._render([source(1, passage), source(2, "alpha beta")])
                self.assertIs(qa.focus_answer("alpha beta gamma", result), result)
        short = qa._render([source(1, "alpha beta"), source(2, "alpha")])
        self.assertIs(qa.focus_answer("alpha beta", short), short)

    def test_equally_strong_pages_cannot_suppress_each_other(self):
        question = "alpha beta gamma delta epsilon"
        items = [source(1, "alpha beta gamma delta"), source(2, "alpha epsilon"),
                 source(3, "alpha epsilon")]
        self.assertEqual(support.secondary_ids(question, items), set())

    def test_recheck_preserves_the_only_value(self):
        question = "What is the contact email for the internal support team?"
        items = [source(1, "internal support team contact email"),
                 source(2, "email support@example.org")]
        result = qa._render(items)
        self.assertEqual(support.secondary_ids(question, items), {2})
        self.assertIs(qa.focus_answer(question, result), result)

    def test_no_inference_or_rewriting_for_non_answers(self):
        for result in (qa._abstain("insufficient_evidence"), dict(status="preview")):
            self.assertIs(qa.focus_answer("alpha beta", result), result)

    def test_han_pdf_line_breaks(self):
        items = [source(1, "检查图\n像像素尺寸"), source(2, "图像")]
        self.assertEqual(support.secondary_ids("如何检查图像像素尺寸", items), {2})
