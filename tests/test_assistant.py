from importlib.util import find_spec
from unittest import TestCase, skipUnless
from unittest.mock import patch

AVAILABLE = find_spec("fastapi") is not None
if AVAILABLE:
    from med_evidence import assistant as a


@skipUnless(AVAILABLE, "requires API dependencies")
class AssistantTests(TestCase):
    def plan(self, *items):
        return a.Decision(kind="thyroid", question="测量并查找指南，生成观察草稿",
                          approved=["segment", "measure", "search", "draft"],
                          observations=[dict(name=name, state=state) for name, state in items])

    def test_only_ready_calls_and_feedback(self):
        packet = dict(choices=[dict(finish_reason="tool_calls",
                      message=dict(tool_calls=[a._call("measure", 0)]))])
        with patch.object(a.vision, "_exchange", return_value=packet) as exchange:
            result = a.decide(self.plan(("segment", "ok")))
        self.assertEqual(result, dict(action="call", name="measure", via="model"))
        payload = exchange.call_args.args[1]
        self.assertEqual([s["function"]["name"] for s in payload["tools"]], ["measure", "search"])
        previous, observation = payload["messages"][-2:]
        self.assertEqual(observation["role"], "tool")
        self.assertEqual(observation["tool_call_id"], previous["tool_calls"][0]["id"])

    def test_box_measure_requires_successful_box(self):
        with self.assertRaises(ValueError):
            a.Decision(kind="thyroid", question="测量", approved=["segment", "box"])
        with self.assertRaises(ValueError):
            a.Decision(kind="image", question="草稿", approved=["box", "box_draft"])
        args = dict(kind="image", question="框选分割并测量大小", approved=["box", "box_measure"])
        with self.assertRaises(ValueError):
            a.Decision(**args, observations=[dict(name="box_measure", state="ok")])
        with patch.object(a, "choose", side_effect=lambda body, candidates: candidates[0]):
            self.assertEqual(a.decide(a.Decision(**args))["name"], "box")
            for state, action in [("failed", "skip"), ("ok", "call")]:
                body = a.Decision(**args, observations=[dict(name="box", state=state)])
                result = a.decide(body)
                self.assertEqual((result["action"], result["name"]), (action, "box_measure"))

    def test_guard_and_replan(self):
        with patch.object(a.vision, "_exchange") as exchange:
            result = a.decide(self.plan(("segment", "failed")))
            self.assertEqual((result["action"], result["name"]), ("skip", "measure"))
            result = a.decide(self.plan(("search", "empty")))
            self.assertEqual(result["name"], "refine")
            self.assertEqual(a.decide(self.plan(("segment", "ok"), ("measure", "ok"),
                             ("search", "empty"), ("refine", "empty"), ("draft", "ok"))),
                             {"action": "finish"})
            exchange.assert_not_called()

    def test_deny_scope_and_replay(self):
        for kind, approved in [("image", ["measure"]), ("image", ["segment"]),
                               ("thyroid", ["draft"]), ("none", ["read"]), ("none", ["answer"]*2)]:
            with self.assertRaises(ValueError):
                a.Decision(kind=kind, question="test", approved=approved)
        for feedback in [[("measure", "ok")], [("segment", "ok")]*2, [("refine", "ok")]]:
            with self.assertRaises(ValueError):
                self.plan(*feedback)

    def test_untrusted_call_arguments_and_bad_responses(self):
        bad = a._call("search", 0)
        bad["function"]["arguments"] = '{"path":"unknown"}'
        for calls in ([bad], [a._call("draft", 0)], [a._call("other", 0)], [], [bad, bad]):
            packet = dict(choices=[dict(finish_reason="tool_calls", message=dict(tool_calls=calls))])
            with patch.object(a.vision, "_exchange", return_value=packet):
                result = a.decide(self.plan())
            self.assertEqual((result["via"], result["name"]), ("fallback", "segment"))

    def test_no_repeat_when_local_model_is_offline(self):
        with patch.object(a.vision, "_exchange", side_effect=a.vision.Unavailable()):
            result = a.decide(self.plan(("segment", "ok"), ("measure", "ok"), ("search", "ok")))
        self.assertEqual(result["name"], "draft")
