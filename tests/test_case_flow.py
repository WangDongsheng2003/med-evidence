"""Synthetic cases for the adaptive conference scheduler."""
import asyncio
from threading import Barrier, Event, Thread
import unittest
from unittest.mock import patch

try:
    import httpx
    from fastapi import FastAPI, HTTPException
    from med_evidence import case_flow, case_review, mdt
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None,"requires api extras")
class AdaptiveCase(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.note = dict(role="clinical",tool="note",text="模拟送检单，标本号 S01，取材日期 2026-01-08。")
        self.receipt = dict(role="pathology",tool="note",text="登记标本号 S01，接收日期 2026-01-09。")

    def consult(self,*sources,automatic=True,choose=None,**args):
        body = mdt.Consultation(team=list(mdt.DEPARTMENTS),sources=list(sources),
            automatic=automatic,question="核对标本号和时间顺序",**args)
        with patch.object(mdt,"local_choice",side_effect=choose or (lambda p,d,c:c[0])):
            return mdt.conference(body,self.events.append,Event(),None)

    def test_auto_team_and_manual_override(self):
        single = self.consult(self.note)
        self.assertEqual([r["role"] for r in single["roles"]],["clinical","qc"])
        self.assertEqual(single["deliveries"],[("clinical","qc")])
        self.assertEqual(len(single["plan"]["rounds"]),1)
        self.assertEqual(single["plan"]["jobs"][-1]["depends"],["clinical"])
        self.assertNotIn("未提供病理",single["report"])
        manual = self.consult(self.note,automatic=False)
        self.assertEqual(len(manual["roles"]),5)
        self.assertEqual(len(manual["deliveries"]),20)
        partial = self.consult(self.note,unavailable=[dict(role="ultrasound",tool="measure")])
        self.assertEqual([r["role"] for r in partial["roles"]],["clinical","ultrasound","qc"])
        self.assertTrue(partial["blocked"])

    def test_parallel_extraction_and_barrier_before_review(self):
        barrier = Barrier(2,timeout=3)
        original = case_review.extract
        complete = set()
        def extract(k,rows):
            barrier.wait()
            complete.add(k)
            return original(k,rows)
        def choose(prompt,data,choices):
            if "其他科室" in data:
                self.assertEqual(complete,{"clinical","pathology"})
            return choices[0]
        with patch.object(case_review,"extract",side_effect=extract):
            result = self.consult(self.note,self.receipt,choose=choose)
        self.assertEqual(len(result["plan"]["rounds"]),2)
        self.assertEqual(result["plan"]["handoffs"],[])
        self.assertEqual(len(result["deliveries"]),6)
        self.assertTrue(all(len(r["runs"])==2 for r in result["roles"]))

    def test_filter_unrelated_topics_without_sending_original_text_to_planner(self):
        body = mdt.Consultation(team=["clinical","qc"],question="整理本次资料",
            sources=[dict(role="clinical",tool="note",text="模拟病史，入院日期 2026-01-08。")])
        def choose(prompt,data,choices):
            self.assertNotIn("2026",str(data))
            self.assertEqual(set(choices),{"overview","history"})
            return "history"
        names = {k:mdt.DEPARTMENTS[k][0] for k in body.team}
        plan = mdt.case_plan.build(body,names,choose)
        self.assertEqual(plan["key"],"history")
        self.assertEqual(plan["via"],"本机模型")

    def test_third_round_addresses_only_conflict_owners(self):
        other = dict(role="radiology",tool="note",text="模拟影像，未附序列。")
        result = self.consult(self.note,dict(self.receipt,text="登记标本号 S02。"),other)
        self.assertTrue(result["blocked"])
        flow = result["plan"]
        self.assertEqual(len(flow["rounds"]),3)
        self.assertEqual(set(flow["rounds"][-1]["roles"]),{"clinical","pathology"})
        self.assertEqual(len(flow["handoffs"]),2)
        for item in flow["handoffs"]:
            self.assertNotEqual(item["sender"],item["target"])
            self.assertEqual(item["refs"],["E1.1" if item["target"]=="clinical" else "E2.1"])
        self.assertIn("第 3 轮",result["report"])
        self.assertEqual(sum(e.get("state")=="reply" for e in self.events),2)
        for row in result["roles"]:
            self.assertEqual(len(row["runs"]),3 if row["role"] in ("clinical","pathology") else 2)
            if row["role"] in ("clinical","pathology"):
                self.assertIn("回执",row["review"])

    def test_nominated_specialty_returns_only_its_own_original(self):
        def choose(prompt,data,choices):
            if "其他科室" in data and "pathology" in choices:
                return "pathology"
            if "请求" in data:
                self.assertEqual([r["id"] for r in data["原文"]],["E2.1"])
            return choices[0]
        result = self.consult(self.note,self.receipt,choose=choose)
        job, = result["plan"]["handoffs"]
        self.assertEqual((job["sender"],job["target"]),("clinical","pathology"))
        self.assertEqual(job["refs"],["E2.1"])
        self.assertEqual(job["reason"],"peer")
        self.assertIn("收到病理科回执",result["roles"][0]["review"])

    def test_retry_only_one_failed_step_and_keep_previous_decisions(self):
        calls = []
        def choose(prompt,data,choices):
            if "本科资料" in data:
                calls.append(choices)
                if len(calls)==1:
                    raise HTTPException(503,"test unavailable")
            return choices[0]
        result = self.consult(self.note,choose=choose)
        self.assertEqual(len(calls),2)
        self.assertEqual(len(result["plan"]["retries"]),1)
        self.assertFalse(result["blocked"])
        calls.clear()
        def down(prompt,data,choices):
            if "本科资料" in data:
                calls.append(choices)
                raise mdt.vision.Unavailable()
            return choices[0]
        self.assertTrue(self.consult(self.note,choose=down)["blocked"])
        self.assertEqual(len(calls),2)

    def test_pause_resume_stop_and_expiration(self):
        ctl = case_flow.Control()
        ctl.change("pause")
        started,passed = Event(),Event()
        def worker():
            started.set()
            ctl.checkpoint()
            passed.set()
        thread = Thread(target=worker)
        thread.start()
        self.assertTrue(started.wait(1))
        self.assertFalse(passed.wait(.06))
        ctl.change("resume")
        thread.join(2)
        self.assertTrue(passed.is_set())
        ctl.change("cancel")
        self.assertEqual(ctl.change("resume"),"stopped")
        with self.assertRaises(InterruptedError):
            ctl.checkpoint()
        expired = case_flow.Control(timeout=.01)
        expired.change("pause")
        with self.assertRaises(InterruptedError):
            expired.checkpoint()


@unittest.skipIf(mdt is None,"requires api extras")
class ControlApi(unittest.IsolatedAsyncioTestCase):
    async def test_control_token_scoped_to_one_live_stream(self):
        app = FastAPI()
        mdt.mount(app)
        headers = {"X-Med-Evidence":"local"}
        path = "/assistant/mdt/control"
        case = dict(team=["qc","clinical"],question="核对",sources=[
            dict(role="clinical",tool="note",text="模拟病史。")])
        arrived,release = Event(),Event()
        receipts = []
        def hold(*args,control,**kwargs):
            receipts.append(control.ticket)
            arrived.set()
            release.wait(3)
            control.checkpoint()
            return {"report":"完成"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://localhost") as client:
            with patch.object(mdt,"runtime",return_value=None),patch.object(mdt,"conference",side_effect=hold):
                stream = asyncio.create_task(client.post("/assistant/mdt",headers=headers,json=case))
                self.assertTrue(await asyncio.to_thread(arrived.wait,3))
                body = dict(ticket=receipts[0],action="pause")
                try:
                    self.assertEqual((await client.post(path,json=body)).status_code,403)
                    bad = dict(body,ticket="0"*32)
                    self.assertEqual((await client.post(path,headers=headers,json=bad)).status_code,404)
                    self.assertEqual((await client.post(path,headers=headers,json=body)).json()["state"],"paused")
                    release.set()
                    self.assertEqual((await client.post("/assistant/mdt",headers=headers,json=case)).status_code,429)
                finally:
                    release.set()
                    await client.post(path,headers=headers,json=dict(body,action="cancel"))
                text = (await stream).text
                self.assertNotIn('"result"',text)
                self.assertIn('"error"',text)
                self.assertFalse(mdt.SLOT.locked())
                self.assertEqual((await client.post(path,headers=headers,json=body)).status_code,404)
