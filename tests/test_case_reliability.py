"""Synthetic failures at the model, local read and job boundaries."""
import json
from threading import Event
import unittest
from unittest.mock import Mock, patch

try:
    import httpx
    from fastapi import FastAPI, HTTPException
    from med_evidence import case_actions, case_execution, case_flow, case_reliability, mdt, vision
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None,"requires API dependencies")
class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.body = mdt.Consultation(question="只核对最近 2 条日期和 TSH。",automatic=True,
            team=list(mdt.DEPARTMENTS),sources=[
                dict(role="clinical",tool="note",text="模拟记录，检验日期 2026-01-01，TSH 2.5 mIU/L，CRP 3 mg/L。"),
                dict(role="pathology",tool="note",text="模拟记录，标本号 S01，接收日期 2026-01-02。")])
        self.model = Mock(side_effect=lambda p,d,c:c[0])
        self.schedule = Mock(side_effect=lambda q,p,o,h:(o[0],"本机模型"))
        self.stop = Event()
        self.events = []

    def consult(self, emit=None, **limits):
        runtime = case_execution.Execution(limits=case_reliability.Limits(backoff=0,**limits))
        with patch.object(mdt,"local_choice",self.model):
            result = mdt.conference(self.body,emit or self.events.append,self.stop,None,
                                    dispatcher=self.schedule,execution=runtime,parallel=True)
        self.audit = result["performance"]["reliability"]
        return result

    def test_shared_offline_breaker_and_new_run_reset(self):
        self.model.side_effect = ConnectionRefusedError("private detail")
        with self.assertLogs(case_reliability.LOG,level="WARNING") as log:
            result = self.consult()
        self.assertTrue(result["blocked"])
        self.assertEqual(self.model.call_count,2)
        self.schedule.assert_not_called()
        self.assertEqual(self.audit["retries"],1)
        self.assertTrue(self.audit["disabled"])
        self.assertEqual(result["performance"]["choice_calls"],2)
        trace = self.audit["trace"]
        self.assertIn(trace,log.output[0])
        self.assertIn("2.5",result["report"])
        self.assertNotRegex(str(log.output)+json.dumps(self.audit,ensure_ascii=False),
                            r"private detail|S01|TSH|模拟记录|2026-01")
        self.model.side_effect = lambda p,d,c:c[0]
        self.assertFalse(self.consult()["blocked"])
        self.assertNotEqual(self.audit["trace"],trace)
        self.assertFalse(self.audit["disabled"])

    def test_invalid_output_not_retried_or_counted_as_outage(self):
        for exc in (ValueError(), HTTPException(422,"invalid"),vision.Unavailable(transient=False)):
            with self.subTest(exc=exc):
                self.model.side_effect = exc
                self.assertTrue(self.consult()["blocked"])
                self.assertEqual(self.audit["retries"],0)
                self.assertEqual(self.audit["events"][0]["code"],"invalid")
                self.assertFalse(self.audit["disabled"])

    def test_budget_includes_scheduler_and_does_not_retry_last_credit(self):
        result = self.consult(model_calls=1)
        self.assertTrue(result["blocked"])
        self.assertEqual(self.audit["calls"],1)
        self.assertIn("预算",self.audit["disabled"])
        self.schedule.assert_not_called()
        self.model.side_effect = TimeoutError()
        self.consult(model_calls=1)
        self.assertEqual(self.audit["retries"],0)
        self.assertEqual(self.audit["calls"],1)
        self.consult(model_seconds=0)
        self.assertEqual(self.audit["calls"],0)

    def test_stop_during_retry_never_sends_again(self):
        self.model.side_effect = TimeoutError()
        def cancel(event):
            if event.get("state")=="retry":
                self.stop.set()
        with self.assertRaises(InterruptedError):
            self.consult(emit=cancel)
        self.assertEqual(self.model.call_count,1)

    def test_read_retry_keeps_successful_siblings_and_blocks_replays(self):
        dates = [dict(text="模拟日期",refs=["E1.1"])]
        with patch.object(case_actions,"timeline",side_effect=[TimeoutError(),dates]) as timeline, \
             patch.object(case_actions,"lab_results",wraps=case_actions.lab_results) as labs:
            self.assertFalse(self.consult()["blocked"])
            self.assertEqual(timeline.call_count,2)
            labs.assert_called_once()
        self.assertEqual(self.audit["retries"],1)
        self.assertEqual(self.audit["reads"],3)
        policy = case_reliability.Policy(self.stop,lambda:None,self.events.append,{})
        self.assertFalse(policy.reserve("timeline"))
        self.assertEqual(policy.reserve("timeline"),"duplicate")
        self.assertFalse(policy.reserve("timeline",retry=True))
        self.assertEqual(policy.reserve("timeline",retry=True),"duplicate")
        self.assertTrue(self.consult(read_attempts=1)["blocked"])
        self.assertEqual(self.audit["reads"],1)
        self.assertIn("budget",[r["code"] for r in self.audit["events"]])

    def test_scheduler_outage_does_not_retry_through_another_model_path(self):
        self.schedule.side_effect=TimeoutError()
        result=self.consult()
        self.assertEqual(self.schedule.call_count,2)
        self.assertEqual(self.audit["retries"],1)
        self.assertTrue(result["blocked"])
        self.assertIn("规则回退",[a["via"] for a in result["plan"]["actions"]])
        self.assertEqual(self.audit["calls"],self.model.call_count+2)
        self.assertEqual(self.audit["events"][-1]["code"],"skipped")

    def test_invalid_model_payload_is_not_a_transport_outage(self):
        self.model = mdt.local_choice
        with patch.object(vision,"_exchange",return_value={"choices":[]}) as exchange:
            result=self.consult()
        self.assertTrue(result["blocked"])
        self.assertEqual(self.audit["retries"],0)
        self.assertGreater(exchange.call_count,1)
        self.assertFalse(self.audit["disabled"])
        self.assertEqual(vision.request_budget.get(),None)

    def test_late_read_is_discarded_and_not_submitted_again(self):
        release = Event()
        def late(*args):
            release.wait(2)
            return [dict(text="迟到的结果",refs=["E1.1"])]
        try:
            with patch.object(case_actions,"timeline",side_effect=late) as read:
                result = self.consult(read_seconds=.1)
                read.assert_called_once()
                self.assertTrue(result["blocked"])
                self.assertIn("timeout",[r["code"] for r in self.audit["events"]])
                self.assertNotIn("迟到的结果",str(result))
                self.assertIn("find_text",[r["key"] for r in result["plan"]["actions"]])
        finally:
            release.set()

    def test_broken_lab_tool_recovers_only_requested_clinical_source(self):
        for target in ("lab_results","case_metrics.clinical"):
            with self.subTest(target=target),patch("med_evidence.case_actions."+target,side_effect=RuntimeError):
                result = self.consult()
                self.assertTrue(result["blocked"])
                action = next(a for a in result["plan"]["actions"] if a["key"]=="clinical_text")
                self.assertEqual(action["refs"],["E1.1"])
                excerpts = [r["text"] for r in result["assessment"]["lines"] if "临床原句" in r["text"]]
                self.assertEqual(excerpts,["临床原句（未核验）　TSH 2.5 mIU/L"])

    def test_pause_does_not_consume_work_time_or_revive_expired_pause(self):
        with patch.object(case_flow,"monotonic",return_value=100) as clock:
            control = case_flow.Control(timeout=10,active_seconds=4)
            clock.return_value=102
            control.change("pause")
            clock.return_value=110
            control.change("resume")
            self.assertEqual(control.remaining(),2)
            clock.return_value=113
            self.assertTrue(control.wait(0))
            with self.assertRaises(case_flow.TimeLimit):
                control.checkpoint()
            other=case_flow.Control(timeout=1)
            other.change("pause")
            clock.return_value=115
            self.assertEqual(other.change("resume"),"stopped")


@unittest.skipIf(mdt is None,"requires API dependencies")
class StreamFailures(unittest.IsolatedAsyncioTestCase):
    async def test_terminal_deadline_has_trace_and_releases_slot(self):
        app=FastAPI()
        mdt.mount(app)
        body=dict(team=["clinical","qc"],question="核对日期",
                  sources=[dict(role="clinical",tool="note",text="模拟记录")])
        headers={"X-Med-Evidence":"local"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as c:
            control=case_flow.Control(active_seconds=0)
            with patch.object(case_flow,"Control",return_value=control):
                res=await c.post("/assistant/mdt",json=body,headers=headers)
            last=json.loads(res.text.splitlines()[-1])
            self.assertRegex(last["error"],"执行上限.*追踪号 [0-9a-f]{16}")
            self.assertNotIn("result",last)
            self.assertNotIn(control.ticket,last["error"])
            self.assertFalse(mdt.SLOT.locked())
