"""Failure injection without model weights or external services."""
from contextlib import redirect_stdout
from io import StringIO
import json
import multiprocessing
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, call, patch

from med_evidence import agent, library, measurement, qa, sessions, timed_chat
from med_evidence.__main__ import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
QUESTION = "像素间距缺失时保留什么"
READ = '{"tool":"read","sources":[1]}'
ANSWER = '{"tool":"answer","sources":[1]}'


def slow_worker(channel, path):
    with channel:
        channel.recv()
        time.sleep(30)


def echo_worker(channel, path):
    with channel:
        for _ in range(2):
            request, _ = channel.recv()
            channel.send(("ok", request))


class GuardrailTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "index.sqlite3"
        library.sync(self.db, EXAMPLES)

    @patch("med_evidence.agent.time.sleep")
    def test_recovery_retries_model_only(self, sleep):
        complete = Mock(side_effect=[TimeoutError("private"), READ, ConnectionError(), ANSWER])
        with patch.object(agent, "_read", wraps=agent._read) as read:
            result = agent.run(self.db, QUESTION, complete, retries=2, k=1)
        read.assert_called_once()
        self.assertEqual(result["status"], "answered")
        self.assertEqual(sleep.call_args_list, [call(0.1), call(0.2)])
        self.assertEqual([e["tool"] for e in result["trace"]], ["search", "model", "read", "model", "answer"])
        self.assertEqual(result["steps"], 5)
        self.assertNotIn("private", str(result))
        self.assertEqual(result["citations"][0]["page"], 2)

    @patch("med_evidence.agent.time.sleep")
    def test_allowance_shared_across_entire_turn(self, sleep):
        complete = Mock(side_effect=[TimeoutError(), READ, ConnectionError(), ANSWER])
        result = agent.run(self.db, QUESTION, complete, retries=1)
        self.assertEqual(complete.call_count, 3)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "model_connection")
        self.assertFalse(result["trace"][-1]["retry"])
        self.assertEqual(result["citations"], [])
        sleep.assert_called_once()

    @patch("med_evidence.agent.time.sleep")
    def test_no_retry_when_no_budget(self, sleep):
        for opts in ({}, {"max_steps": 2, "retries": 2}, {"max_steps": 3, "retries": 2}):
            complete = Mock(side_effect=TimeoutError())
            result = agent.run(self.db, QUESTION, complete, **opts)
            self.assertEqual(result["reason"], "model_timeout")
            self.assertEqual(result["steps"], 2)
            complete.assert_called_once()
        sleep.assert_not_called()

    def test_permanent_model_failures_and_invalid_calls_never_retry(self):
        cases = [(qa.ModelUnavailable(), "model_unavailable"), (qa.GenerationError(), "generation_error"),
                 (qa.OutputLimit(), "output_limit"),
                 ("not-json", "invalid_call"), ('{"tool":"write","sources":[1]}', "invalid_call"),
                 ('{"tool":"read","sources":[2]}', "invalid_source")]
        for outcome, reason in cases:
            with self.subTest(reason=reason), patch.object(agent, "_read", side_effect=AssertionError):
                complete = Mock(side_effect=[outcome])
                result = agent.run(self.db, QUESTION, complete, retries=2, k=1)
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["citations"], [])
                complete.assert_called_once()

    def test_filter_hides_denied_snippets_ids_and_citations_even_with_plan(self):
        for plan in (False, True):
            complete = Mock(side_effect=[READ, ANSWER])
            result = agent.run(self.db, QUESTION, complete, plan=plan, allow_pages=[2])
            self.assertEqual([c["page"] for c in result["citations"]], [2])
            search = result["trace"][0]
            self.assertEqual(search["filtered"], 2)
            self.assertEqual([c["page"] for c in search["candidates"]], [2])
            first = json.loads(complete.call_args_list[0].args[0][1]["content"])
            self.assertEqual([x["id"] for x in first["unread"]], [1])
            self.assertNotIn("AREA", str(complete.call_args_list))
            self.assertNotIn("SIZE", str(complete.call_args_list))

    def test_denied_page_does_not_start_model(self):
        for pages in ([], [1, 3]):
            result = agent.run(self.db, QUESTION, self.fail, allow_pages=pages, k=1)
            self.assertEqual(result["reason"], "page_denied")
            self.assertEqual(result["trace"][0]["candidates"], [])
            self.assertEqual(result["steps"], 1)

    def test_denied_id_is_rejected_before_read(self):
        with patch.object(agent, "_read", side_effect=AssertionError):
            result = agent.run(self.db, QUESTION, lambda *_: '{"tool":"read","sources":[2]}',
                               allow_pages=[2], retries=2)
        self.assertEqual(result["reason"], "invalid_source")

    def test_recheck_page_during_read(self):
        hit = library.query(self.db, QUESTION, 1)["hits"][0]
        hit["page"] = 1
        with self.assertRaises(ValueError):
            agent._read(self.db, {1: hit}, [1])

    def test_failed_turn_leaves_last_successful_turn_available(self):
        sessions.chat(self.db, "demo", QUESTION, Mock(side_effect=[READ, ANSWER]))
        failed = sessions.chat(self.db, "demo", QUESTION, Mock(side_effect=TimeoutError()))
        self.assertIsNone(failed["turn"])
        self.assertEqual(len(sessions.history(self.db, "demo")["turns"]), 1)
        follow = sessions.chat(self.db, "demo", "这种情况下还能输出平方毫米面积吗？",
                               Mock(side_effect=[READ, ANSWER]))
        self.assertEqual((follow["turn"], follow["from_turn"]), (2, 1))

    def test_measurement_survives_failure_and_page_denial(self):
        facts = measurement.measure(EXAMPLES / "mask.png", [32, 32], [0.5, 0.5])
        for pages, reason in (([1], "model_timeout"), ([], "page_denied")):
            result = measurement.explain(self.db, facts, Mock(side_effect=TimeoutError()), allow_pages=pages)
            self.assertEqual(result["reason"], reason)
            self.assertEqual(result["measurement"]["area_mm2"], 25)
            self.assertEqual(result["citations"], [])
            self.assertEqual(len(result["trace"]), result["steps"])

    def test_option_validation(self):
        for bad in (-1, True, 3, 1.5):
            with self.assertRaises(ValueError):
                agent.run(self.db, QUESTION, self.fail, retries=bad)
        for bad in ([0], [-1], [True], ["2"], 2):
            with self.assertRaises(ValueError):
                agent.run(self.db, QUESTION, self.fail, allow_pages=bad)
        for bad in (0, True, -1, 601, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                timed_chat.TimedChat(None, bad)

    def test_cli_propagates_limits_and_closes_worker(self):
        argv = ["med_evidence", "agent", QUESTION, "--db", str(self.db),
                "--allow-page", "2", "--allow-page", "3", "--model-timeout", "10", "--retries", "1"]
        with (patch("sys.argv", argv), patch("med_evidence.__main__.TimedChat") as chat,
              redirect_stdout(StringIO()) as out, patch("med_evidence.agent.time.sleep")):
            chat.return_value.complete.side_effect = [TimeoutError(), READ, ANSWER]
            main()
        chat.return_value.close.assert_called_once()
        result = json.loads(out.getvalue())
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["trace"][0]["filtered"], 1)
        self.assertEqual(result["trace"][1]["reason"], "model_timeout")


class ProcessTests(unittest.TestCase):
    def test_output_limit_survives_worker_boundary(self):
        chat = timed_chat.TimedChat(None, 10)
        chat.process = Mock()
        chat.channel = Mock()
        usage = dict(prompt_tokens=7, completion_tokens=128)
        chat.channel.recv.return_value = ("output_limit", None, usage)
        messages = qa._messages(QUESTION, [dict(id=1, text=QUESTION)])
        with self.assertRaises(qa.OutputLimit):
            chat(messages)
        chat.channel.send.assert_called_once_with((messages, qa.selection_schema(messages)))
        self.assertEqual(chat.last_usage, usage)

    def test_timeout_reaps_worker_and_next_request_starts_clean(self):
        before = {child.pid for child in multiprocessing.active_children()}
        chat = timed_chat.TimedChat(None, 0.1)
        self.addCleanup(chat.close)
        with patch.object(timed_chat, "_serve", slow_worker), self.assertRaises(TimeoutError):
            chat.complete([], {})
        self.assertIsNone(chat.process)
        self.assertFalse({child.pid for child in multiprocessing.active_children()} - before)
        chat.seconds = 15
        with patch.object(timed_chat, "_serve", echo_worker):
            self.assertEqual(chat.complete("first", {}), "first")
            pid = chat.process.pid
            self.assertEqual(chat.complete("second", {}), "second")
            self.assertEqual(chat.process.pid, pid)
        chat.close()
        self.assertIsNone(chat.process)

    def test_missing_file_is_permanent(self):
        chat = timed_chat.TimedChat(Path("missing-test-model.gguf"), 15)
        self.addCleanup(chat.close)
        with self.assertRaises(qa.ModelUnavailable):
            chat.complete([], {})
