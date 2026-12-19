from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from med_evidence import library, qa

try:
    import httpx
    from med_evidence import deepseek
    from med_evidence.api import create_app
    from med_evidence.catalog import Catalog
except ImportError:
    httpx = None


def frames(response):
    return [(x.splitlines()[0][7:], json.loads(x.splitlines()[1][6:]))
            for x in response.text.strip().split("\n\n")]


@unittest.skipIf(httpx is None, "requires api extras")
class StreamingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = root / "manual.db"
        folder = Path("examples")
        library.sync(db, folder)
        catalog = Catalog(db, folder)
        app = create_app(db, root / "missing", catalog=catalog)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost",
            headers={"X-Med-Evidence": "local"}))
        self.source = catalog.listing()["documents"][0]["id"]
        self.body = dict(provider="deepseek", session="lab", source=self.source,
                         question="像素间距缺失时保留什么？")
        self.headers = {"X-DeepSeek-Key": "x" * 32}

    async def preview(self):
        response = await self.client.post("/qa/preview", json=self.body)
        self.assertEqual(response.status_code, 200)
        return response.json()

    async def history(self, **options):
        params = dict(session="lab", provider="deepseek", source=self.source)
        params.update(options)
        return (await self.client.get("/qa/history", params=params)).json()["turns"]

    async def stream(self, **changes):
        return await self.client.post("/qa/stream", json=dict(self.body, **changes), headers=self.headers)

    async def test_local_single_turn_constrains_ids_and_discards_truncation(self):
        with patch("med_evidence.api.TimedChat.complete", side_effect=qa.OutputLimit) as complete:
            events = frames(await self.stream(provider="local", session=None, k=1))
        self.assertEqual(events[-1], ("error", {"text": str(qa.OutputLimit())}))
        messages, schema = complete.call_args.args
        self.assertEqual(schema, qa.selection_schema(messages))
        self.assertEqual(schema["properties"]["sources"]["items"]["enum"], [1])

    async def test_local_focus_keeps_supplementary_evidence_links(self):
        with patch("med_evidence.api.TimedChat.complete", return_value='{"sources":[2,1]}') as call:
            events = frames(await self.stream(provider="local", session=None, k=2))
        event, result = events[-1]
        self.assertEqual(event, "done")
        self.assertEqual([c["page"] for c in result["citations"]], [2])
        self.assertEqual([c["page"] for c in result["supplementary"]], [1])
        call.assert_called_once()

    async def test_local_compound_uses_one_scoped_snapshot_and_leaves_cloud_unchanged(self):
        q = "前景像素数如何计算？像素间距缺失时保留什么？"
        with patch("med_evidence.api.TimedChat.complete", return_value='{"sources":[1,2]}') as call:
            events = frames(await self.stream(provider="local", session=None, question=q))
            event, result = events[-1]
            self.assertEqual(event, "done")
            self.assertEqual(len(result["subqueries"]), 2)
            self.assertEqual(json.loads(call.call_args.args[0][-1]["content"])["question"], q)
            bad = frames(await self.stream(provider="local", session=None, question=q, source="0"*64))
            self.assertEqual(bad[-1][1]["reason"], "no_hits")
            call.assert_called_once()
        self.assertNotIn("subqueries", (await self.preview())["data"])

    async def test_preview_and_replay(self):
        info = await self.preview()
        self.assertEqual(set(info["data"]), {"question", "evidence"})
        quote = info["data"]["evidence"][0]
        self.assertEqual(set(quote), {"id", "text"})
        line = "[1] " + quote["text"]

        async def mock_stream(key, data, usage):
            usage.update(prompt_tokens=24, completion_tokens=3)
            self.assertEqual(info["data"], data)
            yield "[1]"

        with patch.object(deepseek, "stream", mock_stream):
            response = await self.stream(confirmation=info["confirmation"])
            events = frames(response)
            self.assertEqual([k for k, _ in events], ["status", "status", "delta", "done"])
            self.assertEqual(events[-1][1]["answer"], line)
            self.assertEqual(events[-1][1]["stats"]["usage"]["prompt_tokens"], 24)
            self.assertNotIn("x" * 32, response.text)
            self.assertEqual((await self.history())[0]["answer"], line)
            self.assertFalse(await self.history(provider="local"))
            self.assertFalse(await self.history(source=""))
            stale = await self.stream(confirmation=info["confirmation"])
            self.assertEqual(frames(stale)[-1][0], "error")

    async def test_no_send_without_approval(self):
        with patch.object(deepseek, "stream") as remote:
            info = await self.preview()
            for changes in [{}, dict(question="像素间距是什么？", confirmation=info["confirmation"])]:
                self.assertEqual(frames(await self.stream(**changes))[-1][0], "error")
            for changes in [dict(source="0"*64), dict(question="像素间距文件如何导出到飞书？")]:
                self.assertEqual(frames(await self.stream(**changes))[-1][1]["status"], "abstained")
            denied = await self.client.post("/qa/preview", json=self.body, headers={"Origin": "https://example.org"})
            self.assertEqual(denied.status_code, 403)
            remote.assert_not_called()

    async def test_missing_value_stops_before_cloud_and_before_local_inference(self):
        self.body["question"] = "像素间距缺失时保留什么？手册的联系邮箱是什么？"
        with patch.object(deepseek, "stream") as remote, patch("med_evidence.streaming.qa.ask") as local:
            self.assertEqual(await self.preview(), {"offline": True})
            for provider in ("deepseek", "local"):
                events = frames(await self.stream(provider=provider, session=None))
                self.assertFalse(any(k == "delta" for k, _ in events))
                result = events[-1][1]
                self.assertEqual(result["reason"], "missing_value")
                self.assertEqual(result["stats"]["provider"], "offline")
                self.assertEqual(result["citations"], [])
            remote.assert_not_called()
            local.assert_not_called()

    async def test_cloud_cannot_stream_unverified_selection(self):
        self.body["question"] = "像素间距的联系邮箱是什么？"
        choices = [dict(id=1, evidence_id="a", span=(0, 1), text="像素间距的联系邮箱未填。"),
                   dict(id=2, evidence_id="b", span=(0, 1), text="像素间距的联系邮箱为 help@example.org。")]
        async def select(key, data, usage):
            yield "[1]"
        with patch.object(deepseek, "candidates", return_value=choices), patch.object(deepseek, "stream", select):
            info = await self.preview()
            events = frames(await self.stream(confirmation=info["confirmation"]))
            self.assertFalse(any(k == "delta" for k, _ in events))
            result = events[-1][1]
            self.assertEqual(result["reason"], "missing_value")
            self.assertEqual(result["trace"][-1]["accepted"], [])
            self.assertEqual((await self.history())[0]["evidence_ids"], [])

    async def test_invalid_or_interrupted_never_saved(self):
        info = await self.preview()
        for suffix in ("[99]", "[1] 改写的原文。", "", "[]"):
            async def broken(key, data, usage):
                if suffix:
                    yield suffix
                else:
                    yield "[1]"
                raise deepseek.CloudError("interrupted")
            with patch.object(deepseek, "stream", broken):
                events = frames(await self.stream(confirmation=info["confirmation"]))
                self.assertEqual(events[-1][0], "error")
                self.assertFalse(await self.history())

    async def test_cloud_failures_are_distinct_and_do_not_echo_details(self):
        blocked = httpx.ConnectError("private")
        blocked.__cause__ = OSError("private")
        blocked.__cause__.__context__ = ExceptionGroup("private", [PermissionError(13, "private")])
        for failure, message in [(blocked, "系统阻止"), (httpx.ConnectError("private"), "直连"),
                                 (httpx.ReadError("private"), "通信中断"),
                                 (ValueError("private"), "无法解析")]:
            with patch.object(httpx.AsyncClient, "stream", side_effect=failure):
                with self.assertRaisesRegex(deepseek.CloudError, message) as raised:
                    await anext(deepseek.stream("unused", {}))
                self.assertNotIn("private", str(raised.exception))

    async def test_upstream_frames(self):
        def packet(text, finish=None):
            choice = dict(delta=dict(content=text), finish_reason=finish)
            return "data: " + json.dumps(dict(choices=[choice])) + "\n\n"
        start = ": keepalive\n\n" + packet("[1") + packet("]\n[2]", "stop")
        async def parse(text):
            return [x async for x in deepseek.lines(httpx.Response(200, text=text))]
        self.assertEqual(await parse(start + "data: [DONE]\n\n"), ["[1]", "[2]"])
        for data in [start, packet("[]", "length"), packet("[]") + "data: [DONE]\n\n"]:
            with self.assertRaises(deepseek.CloudError):
                await parse(data)

    async def test_usage_on_last_frame_is_sanitized(self):
        usage = {}
        packet = dict(usage=dict(prompt_tokens=100, completion_tokens=8, prompt_cache_hit_tokens=40,
                                 other="do not show"), choices=[dict(delta={"content": "[1]"}, finish_reason="stop")])
        response = httpx.Response(200, text="data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n")
        self.assertEqual([x async for x in deepseek.lines(response, usage)], ["[1]"])
        self.assertEqual(usage, dict(prompt_tokens=100, completion_tokens=8, cached_tokens=40,
                                     cny_range=[0.0000928, 0.0001856]))
        self.assertEqual(deepseek.usage_stats({"prompt_tokens": True, "completion_tokens": 1}), {})
        self.assertEqual(deepseek.usage_stats(dict(prompt_tokens=100, completion_tokens=8))["cny_range"],
                         [0.000034, 0.000264])

    async def test_optional_report_is_bound_to_its_index(self):
        from med_evidence.evaluation import load_report
        folder = Path("examples")
        root = Path(self.enterContext(TemporaryDirectory()))
        db, report = root / "demo.db", root / "report.json"
        library.sync(db, folder)
        meta = library.documents(db)
        files = meta.pop("files")
        docs = {row["document"]: row["sha256"] for row in files}
        data = dict(version=1, documents=docs, settings=meta, k=3, cases=[{}],
                    dataset="test", local={"test": 1}, retrieval={"test": 1})
        report.write_text(json.dumps(data))
        self.assertEqual(load_report(db, report)["dataset"], "test")
        second = root / "second.json"
        second.write_text(json.dumps(dict(data, dataset="second")))
        app = create_app(db, root / "missing", catalog=Catalog(db, folder), report=[report, second])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://localhost") as client:
            response = await client.get("/qa/benchmark", headers={"X-Med-Evidence": "local"})
            self.assertEqual(response.json()["dataset"], "test")
            self.assertEqual(response.json()["alternatives"][0]["dataset"], "second")
        data["settings"]["overlap"] += 1
        report.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            load_report(db, report)
        self.assertEqual((await self.client.get("/qa/benchmark")).status_code, 404)

    async def test_numbered_items_across_overlapping_chunks(self):
        conn = self.enterContext(closing(sqlite3.connect(":memory:")))
        conn.execute("CREATE TABLE chunks(ref, hash, page, start, end, text)")
        conn.execute("CREATE TABLE sources(hash, name)")
        first = "①像素间距缺失时，\n保留像素值；"
        second = "②像素间距明确时，保留毫米值；但不保留估算值。"
        page = "像素间距的其他说明\ua3ae" + first + "\n" + second
        cut = page.index("保留像素值")
        for ref, doc, num, offset, text in [
            ("previous", "doc", 1, 0, page[:cut + 10]),
            ("hit", "doc", 1, cut, page[cut:]),
            ("foreign", "other", 1, 0, page),
            ("other-page", "doc", 2, 0, page),
        ]:
            conn.execute("INSERT INTO chunks VALUES (?,?,?,?,?,?)",
                         (ref, doc, num, offset, offset + len(text), text))
        hit = library._quote(conn, "hit")
        choices = deepseek.candidates(conn, [hit], "像素间距缺失或明确时保留什么？")
        self.assertEqual([c["text"] for c in choices], [first.replace("\n", " "), second])
        self.assertEqual([c["evidence_id"] for c in choices], ["previous", "hit"])
        for c in choices:
            src = library._quote(conn, c["evidence_id"])
            self.assertEqual(" ".join(src["text"].split())[slice(*c["span"])], c["text"])
        self.assertEqual(deepseek.selection("[2,1]", choices, {}), choices[::-1])
        for line in ["[1] 保留像素值。", "[true]", "[1,1]", "[0]", "[-1]", "[3]", "[1.0]"]:
            with self.assertRaises(deepseek.CloudError):
                deepseek.selection(line, choices, {})
        with self.assertRaises(deepseek.CloudError):
            deepseek.selection("[1]", choices, {1: (0, 5)})

    async def test_two_ids_and_refusal(self):
        info = await self.preview()
        excerpts = info["data"]["evidence"]
        self.assertGreaterEqual(len(excerpts), 2)
        async def answer(key, data, usage):
            yield "[1,2]"
        with patch.object(deepseek, "stream", answer):
            events = frames(await self.stream(confirmation=info["confirmation"]))
        self.assertEqual([event for event, _ in events][-3:], ["delta", "delta", "done"])
        expected = "\n".join(f"[{c['id']}] {c['text']}" for c in excerpts[:2])
        self.assertEqual(events[-1][1]["answer"], expected)
        self.assertEqual((await self.history())[0]["answer"], expected)
        async def refuse(key, data, usage):
            yield "[]"
        with patch.object(deepseek, "stream", refuse):
            preview = await self.preview()
            events = frames(await self.stream(confirmation=preview["confirmation"]))
        self.assertEqual(events[-1][1]["status"], "abstained")

    async def test_local_and_clarify(self):
        with patch("med_evidence.api.TimedChat.complete", return_value='{"sources":[1]}') as run:
            events = frames(await self.stream(provider="local", session=None))
            self.assertEqual(events[-1][0], "done")
            self.assertIn("保留前景像素数", events[-1][1]["answer"])
            self.assertEqual(events[-1][1]["stats"]["provider"], "local")
            run.assert_called_once()
        result = frames(await self.stream(question="那怎么办？"))[-1][1]
        self.assertEqual(result["status"], "clarify")
        self.assertFalse(await self.history())
