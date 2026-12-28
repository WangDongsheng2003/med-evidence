"""Synthetic cases exercise the production batch dispatcher and cache boundaries."""
from threading import Barrier, Event
import json
import unittest
from unittest.mock import Mock, patch

try:
    from med_evidence import assistant, case_actions, case_execution, case_plan, casebook, mdt
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None,"requires API dependencies")
class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.body = mdt.Consultation(question="只核对标本号、取材到接收相隔几天和 TSH。",automatic=True,
            team=["clinical","pathology","qc"],sources=[
                dict(role="clinical",tool="note",text="标本号 S01，取材日期 2026-01-08。TSH 2.5 mIU/L，CRP 3 mg/L。"),
                dict(role="pathology",tool="note",text="标本号 S01，接收日期 2026-01-09。")])

    def consult(self, body=None, execution=None):
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]), \
             patch.object(assistant,"schedule",side_effect=ValueError):
            return mdt.conference(body or self.body,lambda e:None,Event(),None,
                dispatcher=case_actions.next_tool,parallel=True,execution=execution)

    def test_independent_reads_overlap_and_dependency_waits(self):
        barrier = Barrier(2,timeout=3)
        completed = []
        def overlap(fn):
            def run(*args):
                barrier.wait()
                result = fn(*args)
                completed.append(fn.__name__)
                return result
            return run
        original = mdt.case_metrics.specimen_interval
        def interval(*args):
            self.assertEqual(set(completed),{"timeline","linkage"})
            return original(*args)
        with patch.object(case_actions,"timeline",overlap(case_actions.timeline)), \
             patch.object(case_actions,"linkage",overlap(case_actions.linkage)), \
             patch.object(mdt.case_metrics,"specimen_interval",side_effect=interval), \
             patch.object(mdt.case_metrics,"clinical",wraps=mdt.case_metrics.clinical) as parse:
            result = self.consult()
        parse.assert_called_once()
        steps = result["plan"]["actions"]
        self.assertEqual(len(completed),2)
        self.assertEqual([s["batch"] for s in steps],[1,1,1,None])
        self.assertEqual(steps[-1]["key"],"interval")
        self.assertTrue(all(s["ms"]>=0 for s in steps))
        lab = next(s for s in steps if s["key"]=="labs")
        self.assertTrue(lab["reused"])
        self.assertEqual(lab["arguments"],{"tests":"TSH"})
        self.assertIn("相隔 1 天",str(result["assessment"]["answer"]))
        self.assertNotIn("CRP",str(result["assessment"]["answer"]))
        self.assertNotIn("S01",json.dumps(result["performance"]))

    def test_partial_failure_and_cancellation_do_not_invent_a_gap(self):
        with patch.object(case_actions,"timeline",side_effect=RuntimeError):
            result = self.consult()
        self.assertTrue(result["blocked"])
        keys = {s["key"]:s["state"] for s in result["plan"]["actions"]}
        self.assertEqual(keys["labs"],"完成")
        self.assertEqual(keys["timeline"],"失败")
        self.assertNotIn("interval",keys)
        self.assertIn("find_text",keys)
        with patch.object(case_actions,"linkage",side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.consult()

    def test_parameter_contract_and_strict_invocation(self):
        question = "只核对最近 1 条日期和 TSH。"
        params = case_actions.parameters(question,case_plan.objectives(question))
        self.assertEqual(params,{"timeline":{"limit":1,"order":"降序"},"labs":{"tests":"TSH"}})
        for raw in ['{"limit":true,"order":"降序"}','{"limit":1.0,"order":"降序"}','{}',
                    '{"limit":1,"order":"降序","file":"x"}','{"limit":1,"order":"降序","limit":1}',
                    '{"limit":2,"order":"降序"}','{"limit":1,"order":"升序"}','[]',None]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.schedule(raw,params)
        self.assertEqual(self.schedule('{"limit":1,"order":"降序"}',params),["timeline"])
        result = self.consult(self.body.model_copy(update={"question":question}))
        dates = next(a for a in result["plan"]["actions"] if a["key"]=="timeline")
        self.assertEqual(dates["count"],1)
        self.assertIn("2026-01-09",str(result["assessment"]["answer"]))
        self.assertNotIn("2026-01-08",str(result["assessment"]["answer"]))

    def schedule(self,raw,params):
        call=assistant._call("timeline",0)
        call["function"]["arguments"]=raw
        packet=dict(choices=[dict(finish_reason="tool_calls",message=dict(tool_calls=[call]))])
        with patch.object(assistant.vision,"_exchange",return_value=packet) as send:
            result=assistant.schedule("核对",["timeline","labs"],descriptions=case_actions.TOOLS,arguments=params)
            schema=send.call_args.args[1]["tools"][0]["function"]["parameters"]
            self.assertEqual(schema["properties"]["limit"]["enum"],[1])
            self.assertFalse(schema["additionalProperties"])
            return result

    def test_cache_is_private_bounded_and_only_successes_are_reused(self):
        runtime=case_execution.Execution()
        model=Mock(side_effect=[RuntimeError,"bad","yes","yes","no"])
        def choose(role="clinical",text="A"):
            return runtime.choose(role,"核对",{"text":text},["yes","no"],model)
        with self.assertRaises(RuntimeError):
            choose()
        with self.assertRaises(ValueError):
            choose()
        self.assertEqual(choose(),"yes")
        self.assertEqual(choose(),"yes")
        choose(role="pathology")
        self.assertEqual(choose(text="B"),"no")
        self.assertEqual(model.call_count,5)
        self.assertEqual(runtime.summary([])["choice_hits"],1)
        for n in range(100):
            runtime.choose("chair","核对",{"id":n},["y"],lambda *args:"y")
        self.assertEqual(len(runtime.cache),runtime.LIMIT)
        self.assertNotIn("clinical",str(runtime.cache))

    def test_snapshot_expiry_and_new_session_do_not_share_decisions(self):
        runtime=case_execution.Execution()
        first=self.consult(execution=runtime)
        store=casebook.Snapshots()
        ticket=store.save(first,runtime.cache.items())
        self.assertNotIn("cache",store.get(ticket))
        store.remember(ticket,"查看日期",dict(focus="dates",label="时间",refs=[]))
        again=self.consult(execution=case_execution.Execution(store.decisions(ticket)))
        self.assertGreater(again["performance"]["choice_hits"],0)
        self.assertEqual(again["performance"]["choice_calls"],0)
        self.assertEqual(again["assessment"]["answer"],first["assessment"]["answer"])
        self.assertNotEqual(first["room"],again["room"])
        store.discard(ticket)
        self.assertEqual(store.decisions(ticket),())
        self.assertEqual(self.consult()["performance"]["choice_hits"],0)
