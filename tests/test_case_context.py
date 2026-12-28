"""Use synthetic notes and local test clients to verify isolated case context."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import httpx
    from fastapi import FastAPI, HTTPException
    from med_evidence import case_context, case_flow, case_stream, casebook, mdt
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None, "requires API dependencies")
class ContextTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name)/"local.db"
        self.body = dict(question="核对报告尺寸",automatic=True,team=["clinical","ultrasound","qc"],
                         sources=[dict(role="ultrasound",tool="note",text="模拟甲状腺超声，左叶结节约 12 × 7 mm。"),
                                  dict(role="clinical",tool="note",text="检验日期 2026-01-02，TSH 2.5 mIU/L。")])
        for mock in [patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]),
                     patch.object(mdt.assistant,"schedule",side_effect=ValueError),
                     patch.object(mdt,"runtime",return_value=None)]:
            mock.start()
            self.addCleanup(mock.stop)

    def client(self):
        app = FastAPI()
        mdt.mount(app,db=self.db)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
            base_url="http://localhost/assistant/mdt/",headers={"X-Med-Evidence":"local"})

    async def run_case(self,client,**params):
        response = await client.post("http://localhost/assistant/mdt",json=dict(self.body,**params),
                                     headers={"X-Case-Reconnect":"1"})
        self.assertEqual(response.status_code,200)
        events = list(map(json.loads,response.text.splitlines()))
        return events[0]["ticket"],events[-1]["result"]

    async def ask(self,client,data,question):
        response = await client.post("follow",json=dict(snapshot=data["snapshot"],question=question))
        self.assertEqual(response.status_code,200)
        return response.json()

    async def test_archive_reload_and_recall_isolated_per_snapshot(self):
        async with self.client() as client:
            ticket,a = await self.run_case(client)
            size = await self.ask(client,a,"尺寸是多少？")
            _,b = await self.run_case(client)
            self.assertFalse((await self.ask(client,b,"我上次问了什么？"))["memory"])
            await self.ask(client,a,"核对检验记录")
            record = (await client.post("archive",json={"snapshot":a["snapshot"]})).json()
            self.assertNotIn(ticket,record["payload"])
            self.assertNotIn(a["snapshot"],record["payload"])
        async with self.client() as client:
            result = (await client.post("restore",json=record)).json()["result"]
            self.assertNotEqual(result["snapshot"],a["snapshot"])
            remembered = await self.ask(client,result,"之前问了什么？")
            self.assertEqual(remembered["memory"]["count"],2)
            self.assertIn("核对检验记录",str(remembered["lines"]))
            lab = await self.ask(client,result,"刚才的原文呢？")
            self.assertIn("TSH",str(lab["lines"]))
            self.assertNotIn("结节",str(lab["lines"]))
            previous = await self.ask(client,result,"之前尺寸的原文呢？")
            self.assertEqual(previous["refs"],size["refs"])
            self.assertNotIn("TSH",str(previous["lines"]))
            tampered = dict(record,payload=record["payload"].replace("尺寸是多少","改变问题"))
            self.assertEqual((await client.post("restore",json=tampered)).status_code,409)

    async def test_compression_retains_topic_anchor_without_verbatim_history(self):
        async with self.client() as client:
            _,data = await self.run_case(client)
            size = await self.ask(client,data,"尺寸是多少？")
            for i in range(15):
                response = await self.ask(client,data,f"核对检验记录{i}"+("补"*110))
            memory = response["memory"]
            self.assertEqual(len(memory["recent"]),5)
            self.assertEqual(memory["count"],16)
            self.assertEqual(memory["older"]["labs"]["count"],10)
            self.assertNotIn("尺寸是多少",str(memory))
            self.assertNotIn("2.5 mIU/L",str(memory))
            self.assertTrue(all(len(item["question"])<=97 for item in memory["recent"]))
            self.assertEqual((await self.ask(client,data,"回看尺寸对应的原文"))["refs"],size["refs"])
            self.assertEqual((await self.ask(client,data,"指定 E9.1 的原文"))["refs"],[])

    async def test_follow_up_respects_requested_lab_and_separate_topics(self):
        async with self.client() as client:
            _,data = await self.run_case(client,sources=[dict(role="clinical",tool="note",
                text="检验日期 2026-03-02，TSH 2.5 mIU/L，CRP 3 mg/L。")])
            for question in ("请核对 TSH。","再详细些"):
                reply = await self.ask(client,data,question)
                self.assertIn("2.5 mIU/L",str(reply["lines"]))
                self.assertNotIn("CRP",str(reply["lines"]))
            self.assertEqual((await self.ask(client,data,"之前的尺寸依据在哪？"))["refs"],[])
            _,changed = await self.run_case(client,revision_of=data["snapshot"])
            self.assertIn("CRP",str(changed["contrast"]["lines"]))

    async def test_direct_parent_contrast_is_not_current_evidence(self):
        async with self.client() as client:
            _,a = await self.run_case(client)
            await self.ask(client,a,"尺寸是多少？")
            _,b = await self.run_case(client,revision_of=a["snapshot"],sources=[
                dict(role="ultrasound",tool="note",text="模拟甲状腺超声，左叶结节约 15 × 8 mm。")])
            self.assertFalse(b.get("memory"))
            difference = await self.ask(client,b,"上版和本版有什么不同？")
            self.assertEqual(difference["focus"],"changes")
            self.assertIn("12 × 7 mm",str(difference["lines"]))
            self.assertNotIn("12 × 7 mm",str(b["evidence"]))
            self.assertNotIn("12 × 7 mm",b["report"])
            self.assertNotIn("12 × 7 mm",str(difference["evidence"]))
            self.assertNotIn("12 × 7 mm",str((await self.ask(client,b,"尺寸是多少？"))["lines"]))
            with self.assertRaises(ValueError):
                case_context.compare(a,dict(b,case=dict(b["case"],parent="wrong")), {})

    async def test_reconnect_reads_one_original_result_and_rejects_missing_jobs(self):
        async with self.client() as client:
            ticket,first = await self.run_case(client)
            with patch.object(mdt,"conference",side_effect=AssertionError):
                response = await client.post("reconnect",json={"ticket":ticket})
                last = json.loads(response.text.splitlines()[-1])
                self.assertEqual(last["result"]["snapshot"],first["snapshot"])
                self.assertEqual(last["result"]["room"],first["room"])
                self.assertEqual(last["inputs"]["sources"],self.body["sources"])
                self.assertEqual(response.headers["cache-control"],"no-store")
                self.assertEqual((await client.post("reconnect",json={"ticket":"0"*32})).status_code,410)
                self.assertEqual((await client.post("reconnect",json={"ticket":ticket,"sources":[]})).status_code,422)
                client.headers.clear()
                self.assertEqual((await client.post("reconnect",json={"ticket":ticket})).status_code,403)

    async def test_disconnect_pause_replay_takeover_and_cancel(self):
        control = case_flow.Control()
        run = case_stream.Run(control,casebook.Snapshots(),True)
        original = run.attach().body_iterator
        await anext(original)
        run.emit(dict(stage="已完成第一步"))
        await original.aclose()
        self.assertIsNotNone(control.deadline)
        current = run.attach(True).body_iterator
        self.assertIsNone(control.deadline)
        await anext(current)
        self.assertIn("第一步",await anext(current))
        latest = run.attach(True).body_iterator
        await current.aclose()
        self.assertIsNone(control.deadline)
        await anext(latest)
        control.change("cancel")
        await latest.aclose()
        with self.assertRaises(HTTPException):
            run.attach(True)

    async def test_expiry_and_legacy_disconnect(self):
        for enabled in (False,True):
            control = case_flow.Control(timeout=.01)
            run = case_stream.Run(control,casebook.Snapshots(),enabled)
            stream = run.attach().body_iterator
            await anext(stream)
            await stream.aclose()
            self.assertEqual(control.stopped.is_set(),not enabled)
            await asyncio.sleep(.02)
            with self.assertRaises(HTTPException):
                run.attach(True)
            with self.assertRaises(InterruptedError):
                control.checkpoint()
