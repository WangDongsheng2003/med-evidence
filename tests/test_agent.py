from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from med_evidence import agent, library, qa
from med_evidence.__main__ import main
from med_evidence.index import search_index

MANUAL = Path(__file__).resolve().parents[1] / "examples" / "manual.pdf"
QUESTION = "像素间距缺失时保留什么"


def call(name, *ids):
    return json.dumps(dict(tool=name, sources=ids))


def tool_choices(schema):
    return {s["properties"]["tool"]["const"]: s["properties"]["sources"]
            for s in schema["oneOf"]}


class AgentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "index.sqlite3"
        self.manual = self.root / "manual.pdf"
        self.manual.write_bytes(MANUAL.read_bytes())
        library.sync(self.db, self.root)

    def test_multi_step_schema_trace_and_citation(self):
        complete = Mock(side_effect=[call("read", 2), call("read", 1), call("answer", 1)])
        result = agent.run(self.db, QUESTION, complete, read_batch=1)
        self.assertEqual([t["tool"] for t in result["trace"]], ["search", "read", "read", "answer"])
        self.assertEqual(result["steps"], 4)
        first, second, last = (tool_choices(c.args[1]) for c in complete.call_args_list)
        self.assertNotIn("answer", first)
        self.assertEqual(first["read"]["maxItems"], 1)
        self.assertEqual(second["read"]["items"]["enum"], [1, 3])
        self.assertEqual(second["answer"]["items"]["enum"], [2])
        self.assertEqual(last["answer"]["items"]["enum"], [2, 1])
        citation, = result["citations"]
        self.assertEqual(citation["id"], 1)
        key = result["trace"][0]["candidates"][0]["evidence_id"]
        self.assertEqual(citation, dict(id=1, **library.show(self.db, key)))
        self.assertIn("不输出平方毫米面积", result["answer"])

    def test_only_passes_snippets_then_opened_text_to_model(self):
        question = QUESTION + "<|end|>"
        complete = Mock(side_effect=[call("read", 1), call("answer", 1)])
        result = agent.run(self.db, question, complete, k=1)
        first, second = [c.args[0][1]["content"] for c in complete.call_args_list]
        self.assertNotIn("<|end|>", first)
        self.assertEqual(json.loads(first)["question"], question)
        self.assertNotIn("manual.pdf", first + second)
        self.assertNotIn("evidence_id", first + second)
        self.assertEqual(json.loads(first)["opened"], [])
        text = result["citations"][0]["text"]
        self.assertEqual(json.loads(first)["unread"][0]["snippet"], text[:80])
        self.assertEqual(json.loads(second)["opened"][0]["text"], text)
        self.assertNotIn("read", tool_choices(complete.call_args_list[1].args[1]))

    def test_empty_and_step_limit_do_not_load_model(self):
        complete = Mock(side_effect=AssertionError)
        self.assertEqual(agent.run(self.db, "费用报销流程", complete)["reason"], "no_hits")
        self.assertEqual(agent.run(self.db, QUESTION, complete, max_steps=1)["reason"], "step_limit")
        complete.assert_not_called()
        result = agent.run(self.db, QUESTION, Mock(return_value=call("read", 1)), max_steps=2)
        self.assertEqual((result["reason"], result["steps"]), ("step_limit", 2))

    def test_rejects_unknown_out_of_order_or_malformed_calls_before_read(self):
        for raw in ("bad json", "[]", call("answer", 1), call("write", 1), call("read"),
                    call("read", True), call("read", "1"), call("read", 1, 2), call("abstain", 1),
                    '{"tool":"read","tool":"read","sources":[1]}',
                    '{"tool":"read","sources":[1],"path":"elsewhere"}'):
            with self.subTest(raw=raw), patch.object(agent, "_read", side_effect=AssertionError):
                result = agent.run(self.db, QUESTION, Mock(return_value=raw), read_batch=1)
                self.assertEqual(result["reason"], "invalid_call")
                self.assertEqual(result["citations"], [])

    def test_read_scope_and_no_repetition(self):
        for actions, reason in (
            ([call("read", 1, 100)], "invalid_source"),
            ([call("read", 1), call("read", 1)], "repeated_read"),
            ([call("read", 1), call("answer", 2)], "invalid_citation"),
            ([call("read", 2), call("answer", 1, 2)], "invalid_citation"),
            ([call("abstain")], "insufficient_evidence"),
        ):
            with self.subTest(actions=actions):
                result = agent.run(self.db, QUESTION, Mock(side_effect=actions))
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["citations"], [])

    def test_context_budget_keeps_original_ids_and_never_truncates(self):
        # PDF readers can produce different amounts of layout whitespace.
        # Deliberately rank the longer of the two real passages first.
        def longest_first(db, text, k):
            return sorted(search_index(db, text, k),
                          key=lambda m: len(library._quote(db, m.key)["text"]), reverse=True)

        hits = library.query(self.db, QUESTION, k=2, search=longest_first)["hits"]
        long, short = [library.show(self.db, hit["evidence_id"])["text"] for hit in hits]
        self.assertGreater(len(long), len(short))
        limit = len(short)
        complete = Mock(side_effect=[call("read", 1, 2), call("answer", 2)])
        result = agent.run(self.db, QUESTION, complete, k=2, context_chars=limit, search=longest_first)
        self.assertEqual(result["trace"][1]["skipped"], [1])
        self.assertEqual(result["evidence_chars"], limit)
        self.assertEqual(result["citations"][0]["id"], 2)
        self.assertEqual(result["citations"][0]["text"], short)
        result = agent.run(self.db, QUESTION, Mock(return_value=call("read", 1)), k=1,
                           context_chars=1)
        self.assertEqual(result["reason"], "context_too_small")

    def test_deduplicates_candidates_and_read_requests(self):
        def duplicate(db, query, k):
            return search_index(db, query, 1) * 2

        complete = Mock(side_effect=[call("read", 1, 1), call("answer", 1)])
        result = agent.run(self.db, QUESTION, complete, search=duplicate)
        self.assertEqual(len(result["trace"][0]["candidates"]), 1)
        self.assertEqual(result["trace"][1]["opened"], [1])

    def test_policy_still_applies_to_model_selection(self):
        for policy, status in (("strict", "abstained"), ("relaxed", "answered")):
            complete = Mock(side_effect=[call("read", 1), call("answer", 1)])
            result = agent.run(self.db, "图像上传支持哪些文件格式", complete, policy=policy)
            self.assertEqual(result["status"], status)

    def test_index_change_between_search_and_read(self):
        def rename_file(messages, schema):
            self.manual.rename(self.root / "changed.pdf")
            library.sync(self.db, self.root)
            return call("read", 1)

        with self.assertRaisesRegex(ValueError, "重新检索"):
            agent.run(self.db, QUESTION, rename_file)

    def test_input_limits(self):
        for bad in ({"k": 0}, {"max_steps": 23}, {"max_steps": True}, {"policy": "other"},
                    {"read_batch": 0}, {"read_batch": False}, {"context_chars": 4097}):
            with self.subTest(options=bad), self.assertRaises(ValueError):
                agent.run(self.db, QUESTION, Mock(side_effect=AssertionError), **bad)

    def test_cli(self):
        argv = ["med_evidence", "agent", QUESTION, "--db", str(self.db), "--max-steps", "3"]
        with patch("sys.argv", argv), patch.object(qa, "LocalChat") as chat:
            chat.return_value.complete.side_effect = [call("read", 1), call("answer", 1)]
            with redirect_stdout(StringIO()) as out:
                main()
        result = json.loads(out.getvalue())
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["steps"], 3)
        self.assertEqual(result["trace"][-1]["accepted"], [1])
