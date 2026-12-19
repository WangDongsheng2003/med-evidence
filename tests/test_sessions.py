from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from med_evidence import agent, library, qa, sessions
from med_evidence.__main__ import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
FIRST = "像素间距缺失时保留什么？"
NEXT = "这种情况下还能输出平方毫米面积吗？"
OTHER = "掩膜尺寸不一致时怎么办？"


def select(messages, schema):
    data = json.loads(messages[1]["content"])
    tool = "answer" if data["opened"] else "read"
    items = data["opened"] or data["unread"]
    return json.dumps({"tool": tool, "sources": [item["id"] for item in items]})


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "docs"
        self.docs.mkdir()
        self.manual = self.docs / "manual.pdf"
        shutil.copyfile(EXAMPLES / "manual.pdf", self.manual)
        self.db = self.root / "本地 #1.sqlite3"
        library.sync(self.db, self.docs, chunk_size=60, overlap=10)

    def chat(self, question, session="A", **options):
        return sessions.chat(self.db, session, question, select, **options)

    def test_follow_up_stays_bounded_and_uses_fresh_evidence(self):
        self.chat(FIRST)
        complete = Mock(side_effect=select)
        result = sessions.chat(self.db, "A", NEXT, complete)
        self.assertEqual(result["effective_question"], "像素间距缺失时，" + NEXT)
        self.assertEqual((result["turn"], result["from_turn"]), (2, 1))
        self.assertIn("不输出平方毫米面积", result["answer"])
        self.assertEqual(result["trace"][0]["tool"], "search")
        self.assertEqual(result["trace"][-1]["accepted"], [c["id"] for c in result["citations"]])
        self.assertEqual({c["page"] for c in result["citations"]}, {2})
        request = json.loads(complete.call_args_list[0].args[0][1]["content"])
        self.assertEqual(request["question"], result["effective_question"])
        self.assertEqual(request["opened"], [])
        third = self.chat("那还需要核对什么？")
        self.assertEqual(third["from_turn"], 2)
        self.assertEqual(third["effective_question"], "像素间距缺失时，那还需要核对什么？")
        self.assertEqual(third["memory_chars"], result["memory_chars"])

    def test_missing_condition_excludes_ordinary_output_rule(self):
        general = dict(id=1, text="测量面积以工具输出为准。面积等于前景像素数乘以行间距和列间距。")
        missing = dict(id=2, text="缺少像素间距时，不输出平方毫米面积。")
        for items in ([general], [general, missing], [missing, general]):
            with self.subTest(items=items):
                result = dict(policy="strict", trace=[{}], **qa._render(items))
                sessions._check_follow_up(result, "像素间距缺失时", NEXT)
                expected = [missing] if missing in items else []
                self.assertEqual(result["citations"], expected)
                self.assertEqual(result["trace"][-1]["accepted"], [c["id"] for c in expected])
                if not expected:
                    self.assertEqual(result["reason"], "weak_follow_up")

    def test_unknown_session_and_separate_index_cannot_supply_context(self):
        self.chat(FIRST)
        other = self.root / "other.sqlite3"
        library.sync(other, self.docs, chunk_size=60, overlap=10)
        for path, key in ((self.db, "B"), (other, "A")):
            result = sessions.chat(path, key, NEXT, Mock(side_effect=AssertionError))
            self.assertEqual((result["status"], result["reason"]), ("clarify", "missing_context"))
            self.assertEqual(sessions.history(path, key)["turns"], [])
        self.assertFalse(sessions._store(other, "A").exists())

    def test_topic_switch_and_explicit_reference(self):
        self.chat(FIRST)
        other = self.chat(OTHER)
        self.assertEqual(other["effective_question"], OTHER)
        self.assertIsNone(other["from_turn"])
        result = self.chat("还能输出平方毫米面积吗？", from_turn=1)
        self.assertEqual(result["from_turn"], 1)
        self.assertIn("像素间距缺失时", result["effective_question"])
        self.assertNotIn("掩膜", result["effective_question"])
        clean = self.chat(NEXT, standalone=True)
        self.assertEqual(clean["effective_question"], NEXT)
        self.assertIsNone(clean["from_turn"])

    def test_refusal_breaks_automatic_chain(self):
        self.chat(FIRST)
        unrelated = self.chat("这种情况下如何重置登录密码？")
        self.assertEqual(unrelated["reason"], "weak_follow_up")
        self.assertEqual(unrelated["citations"], [])
        self.assertEqual(unrelated["trace"][-1]["accepted"], [])
        self.assertEqual(self.chat(NEXT)["reason"], "missing_context")
        self.assertEqual(self.chat(NEXT, from_turn=1)["status"], "answered")

    def test_ambiguous_topic_needs_clarification(self):
        first = self.chat(FIRST + OTHER)
        self.assertEqual(first["status"], "answered")
        self.assertEqual(self.chat(NEXT)["reason"], "ambiguous_context")

    def test_too_long_never_truncates_condition_or_writes_turn(self):
        self.chat(FIRST)
        for question, budget in ((NEXT, 3), ("这时" + "要" * 398, 400)):
            result = self.chat(question, memory_chars=budget)
            self.assertEqual((result["reason"], result["steps"]), ("memory_limit", 0))
        self.assertEqual(len(sessions.history(self.db, "A")["turns"]), 1)

    def test_history_reconstructs_answers_including_abstentions(self):
        first = self.chat(FIRST)
        self.chat("费用报销流程")
        turns = sessions.history(self.db, "A")["turns"]
        self.assertNotIn("answer", turns[0])
        self.assertNotIn("text", turns[0])
        self.assertEqual(turns[0]["evidence_ids"], [c["evidence_id"] for c in first["citations"]])
        rendered = sessions.history(self.db, "A", answers=True)["turns"]
        self.assertEqual(rendered[0]["answer"], first["answer"])
        self.assertEqual(rendered[1]["answer"], qa.REFUSAL)

    def test_reindex_or_rename_invalidates_previous_context(self):
        self.chat(FIRST)
        library.sync(self.db, self.docs)
        self.assertEqual(self.chat(NEXT)["reason"], "missing_context")
        self.assertEqual(sessions.history(self.db, "A")["turns"], [])
        self.chat(FIRST)
        self.manual.rename(self.docs / "new.pdf")
        library.sync(self.db, self.docs)
        self.assertEqual(self.chat(NEXT)["reason"], "missing_context")

    def test_reading_order_is_part_of_session_version(self):
        self.chat(FIRST)
        library.sync(self.db, self.docs, chunk_size=60, overlap=10, reading_order="native")
        self.assertEqual(self.chat(NEXT)["reason"], "missing_context")

    def test_concurrent_write_preserves_only_the_committed_turn(self):
        def nested(messages, schema):
            if not json.loads(messages[1]["content"])["opened"]:
                self.chat("费用报销流程")
            return select(messages, schema)

        with self.assertRaisesRegex(ValueError, "会话已有新消息"):
            sessions.chat(self.db, "A", FIRST, nested)
        turns = sessions.history(self.db, "A")["turns"]
        self.assertEqual([t["question"] for t in turns], ["费用报销流程"])

    def test_runtime_error_and_index_change_do_not_write(self):
        with self.assertRaises(RuntimeError):
            sessions.chat(self.db, "A", FIRST, Mock(side_effect=RuntimeError))

        def mutate(messages, schema):
            if json.loads(messages[1]["content"])["opened"]:
                library.sync(self.db, self.docs)
            return select(messages, schema)

        with self.assertRaisesRegex(ValueError, "索引发生变化"):
            sessions.chat(self.db, "A", FIRST, mutate)
        self.assertEqual(sessions.history(self.db, "A")["turns"], [])

    def test_window_limit_and_expired_reference(self):
        self.chat(FIRST)
        self.chat(FIRST, session="B")
        for _ in range(sessions.KEEP_TURNS):
            self.chat("费用报销流程")
        rows = sessions.history(self.db, "A")["turns"]
        self.assertEqual(len(rows), sessions.KEEP_TURNS)
        self.assertEqual(rows[0]["turn"], 2)
        self.assertEqual(self.chat(NEXT, from_turn=1)["reason"], "missing_context")
        self.assertEqual(sessions.history(self.db, "B")["turns"][0]["turn"], 1)

    def test_invalid_settings(self):
        for name in ("", "a/b", "../a", "a b", "a" * 65):
            with self.assertRaises(ValueError):
                self.chat(FIRST, session=name)
        for options in ({"memory_chars": 0}, {"memory_chars": 401}, {"memory_chars": True},
                        {"from_turn": 0}, {"from_turn": 1, "standalone": True}):
            with self.assertRaises(ValueError):
                self.chat(FIRST, **options)
        with self.assertRaises(ValueError):
            sessions.history(self.db, "A", limit=0)

    def test_stateless_agent_and_cli_history(self):
        agent.run(self.db, FIRST, select)
        self.assertFalse(sessions._store(self.db, "A").exists())

        def cli(*args):
            argv = ["med_evidence", *args, "--db", str(self.db)]
            with patch("sys.argv", argv), redirect_stdout(StringIO()) as out:
                main()
            return json.loads(out.getvalue())

        with patch.object(qa.LocalChat, "complete", side_effect=select):
            cli("agent", FIRST, "--session", "实验-1")
            result = cli("agent", NEXT, "--session", "实验-1", "--from-turn", "1")
        row, = cli("history", "实验-1", "--answers", "--limit", "1")["turns"]
        self.assertEqual((row["turn"], row["answer"]), (2, result["answer"]))
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            cli("agent", NEXT, "--from-turn", "1")
