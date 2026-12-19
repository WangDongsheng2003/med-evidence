from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from med_evidence import library, qa
from med_evidence.__main__ import main
from med_evidence.index import search_index
from med_evidence.qa_evaluation import evaluate_qa

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SELECT = '{"sources":[1]}'


class PolicyTests(unittest.TestCase):
    def test_aliases_handle_paraphrase_without_modifying_source(self):
        evidence = [{"id": 1, "text": "掩膜尺寸不一致时，暂停面积换算。"}]
        query = "蒙版长宽不符"
        for p in ("strict", "relaxed"):
            self.assertEqual(qa._validate(SELECT, evidence, query, p)["reason"], "weak_overlap")
        matched = qa._validate(SELECT, evidence, query, "aliases")
        self.assertEqual(matched["answer"], "[1] " + evidence[0]["text"])

    def test_repeated_synonyms_are_one_match(self):
        evidence = [{"id": 1, "text": "图像掩膜 mask"}]
        query = "mask 蒙版 文件"
        self.assertEqual(qa._validate(SELECT, evidence, query, "aliases")["reason"], "weak_overlap")
        self.assertEqual(qa._validate(SELECT, evidence, query, "relaxed")["status"], "answered")

    def test_policy_cannot_bypass_id_checks(self):
        for p in qa.POLICIES:
            self.assertEqual(qa._validate(SELECT, [], "文件", p)["reason"], "invalid_citation")
        with self.assertRaisesRegex(ValueError, "策略"):
            qa.ask(Path("missing"), "a", None, policy="unknown")


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "index.sqlite3"
        self.dataset = self.root / "cases.json"
        self.data = json.loads((EXAMPLES / "evaluation.json").read_text(encoding="utf8"))
        (self.root / "manual.pdf").write_bytes((EXAMPLES / "manual.pdf").read_bytes())
        library.sync(self.db, self.root)

    def prepare(self, *numbers):
        cases = [self.data["cases"][n - 1] for n in numbers]
        self.dataset.write_text(json.dumps(dict(documents=self.data["documents"], cases=cases)),
                                encoding="utf8")

    def test_one_search_and_generation_per_question_and_no_label_leak(self):
        self.data["cases"][3]["phrases"] = ["private gold tag"]
        self.prepare(4, 13, 15)
        search = Mock(wraps=search_index)
        generate = Mock(return_value=SELECT)
        report = evaluate_qa(self.db, self.dataset, generate, search=search)
        self.assertEqual(search.call_count, 3)
        self.assertEqual(generate.call_count, 2)
        self.assertNotIn("private gold tag", str(generate.call_args_list))
        strict = report["metrics"]["strict"]
        self.assertEqual((strict["correct_refusals"], strict["refusal_rate"]), (2, 1))
        self.assertEqual(strict["full_coverage_rate"], 1)
        self.assertEqual(strict["all_phrases_rate"], 0)
        relaxed = report["metrics"]["relaxed"]
        self.assertEqual((relaxed["false_answers"], relaxed["refusal_rate"]), (1, 0.5))

    def test_each_policy_matches_individual_ask(self):
        self.prepare(4, 15)
        generate = Mock(return_value=SELECT)
        for case in evaluate_qa(self.db, self.dataset, generate)["cases"]:
            for p, score in case["policies"].items():
                actual = qa.ask(self.db, case["query"], generate, policy=p)
                self.assertEqual(score["reason"], actual.get("reason"))
                self.assertEqual(score["evidence_ids"], [c["evidence_id"] for c in actual["citations"]])

    def test_extra_page_is_not_exact_and_abstentions_count_as_misses(self):
        self.prepare(4, 11)
        generate = Mock(side_effect=['{"sources":[1,2,1]}', '{"sources":[]}'])
        row = evaluate_qa(self.db, self.dataset, generate)["metrics"]["strict"]
        self.assertEqual(row["exact_pages_rate"], 0)
        self.assertEqual(row["full_coverage_rate"], 0.5)
        self.assertEqual(row["all_phrases_rate"], 0.5)
        self.assertEqual(row["false_refusals"], 1)
        self.assertIsNone(row["refusal_rate"])

    def test_errors_never_count_as_correct_refusals(self):
        self.prepare(15)
        for reply, limit in (("{}", 1600), ('{"sources":[0]}', 1600), (SELECT, 1)):
            row = evaluate_qa(self.db, self.dataset, lambda _: reply, context_chars=limit)
            for m in row["metrics"].values():
                self.assertEqual((m["errors"], m["refusal_rate"]), (1, 0))
                self.assertIsNone(m["all_phrases_rate"])
                self.assertIsNone(m["full_coverage_rate"])
        with self.assertRaises(RuntimeError):
            evaluate_qa(self.db, self.dataset, Mock(side_effect=RuntimeError))

    def test_invalid_labels_fail_before_generation(self):
        generate = Mock(side_effect=AssertionError)
        for label in (None, "test", [False], [" "], ["unexpected"]):
            self.data["cases"][14]["phrases"] = label
            self.prepare(4, 15)
            with self.assertRaisesRegex(ValueError, "phrases"):
                evaluate_qa(self.db, self.dataset, generate)
        self.data["documents"]["manual.pdf"] = "0" * 64
        self.prepare(4)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            evaluate_qa(self.db, self.dataset, generate)
        generate.assert_not_called()

    def test_uses_one_snapshot_and_releases_it_before_generation(self):
        self.prepare(4, 11)
        def generate(messages):
            if (self.root / "manual.pdf").exists():
                (self.root / "manual.pdf").rename(self.root / "changed.pdf")
                library.sync(self.db, self.root, chunk_size=60, overlap=10)
            return SELECT

        result = evaluate_qa(self.db, self.dataset, generate)
        for case in result["cases"]:
            self.assertEqual(case["policies"]["strict"]["cited"], ["manual.pdf#2"])
        self.assertEqual(result["chunk_size"], 400)

    def test_cli_reports_details_only_on_request(self):
        self.prepare(4, 15)
        base = ["med_evidence", "evaluate-qa", str(self.dataset), "--db", str(self.db)]
        for extra in ([], ["--details"]):
            with patch("sys.argv", base + extra), patch.object(qa, "LocalChat") as chat:
                chat.return_value.return_value = SELECT
                with redirect_stdout(StringIO()) as stream:
                    main()
                report = json.loads(stream.getvalue())
                self.assertEqual("cases" in report, bool(extra))
                self.assertEqual(set(report["metrics"]), set(qa.POLICIES))
