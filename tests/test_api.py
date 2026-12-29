import asyncio
import json
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from med_evidence import library, measurement, qa, sessions
from med_evidence.__main__ import main

AVAILABLE = all(find_spec(name) for name in ("fastapi", "httpx", "uvicorn", "python_multipart"))
if AVAILABLE:
    import httpx
    from med_evidence.api import create_app

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
QUESTION = "像素间距缺失时保留什么？"
READ = '{"tool":"read","sources":[1]}'
ANSWER = '{"tool":"answer","sources":[1]}'


@unittest.skipUnless(AVAILABLE, "install the api and test extras")
class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.db = root / "index.sqlite3"
        library.sync(self.db, EXAMPLES)
        self.worker = self.enterContext(patch("med_evidence.api.TimedChat")).return_value
        app = create_app(self.db, root / "model.gguf")
        self.addCleanup(self.worker.close.assert_called_once)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"))
        self.form = {"height": 32, "width": 32}
        self.files = {"mask": ("test.png", (EXAMPLES / "mask.png").read_bytes(), "image/png")}

    async def test_box_segment_guards_and_original_size(self):
        from io import BytesIO
        from PIL import Image
        from med_evidence import box_segment as box
        frame = BytesIO()
        Image.new("RGB", (40, 30)).save(frame, "PNG")
        url = "/assistant/box?x=2&y=3&w=20&h=12"
        headers = {"X-Med-Evidence": "local", "Content-Type": "image/png"}
        async def send(path=url, data=frame.getvalue()):
            return await self.client.post(path, headers=headers, content=data)
        self.assertEqual((await self.client.post(url)).status_code, 403)
        self.assertEqual((await send(data=b"bad")).status_code, 422)
        self.assertEqual((await send(url.replace("w=20", "w=40"))).status_code, 422)
        with patch.object(box, "status", return_value="缺少权重"):
            self.assertEqual((await send()).status_code, 503)
        with patch.object(box, "LIMIT", 2):
            self.assertEqual((await send()).status_code, 413)

        def run(folder, coords):
            self.assertEqual(coords, (0.05, 0.1, 0.55, 0.5))
            with Image.open(folder / "input.png") as source:
                self.assertEqual(source.size, (40, 30))
                source.save(folder / "overlay.png")
            mask = Image.new("L", (40, 30))
            mask.paste(255, (5, 6, 15, 12))
            mask.save(folder / "mask.png")

        with TemporaryDirectory() as tmp, patch.object(box, "ROOT", Path(tmp)), \
                patch.object(box, "status", return_value=""), patch.object(box, "invoke", side_effect=run):
            result = await send()
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["area_pixels"], 60)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            with patch.object(box, "invoke", side_effect=OSError("private path")):
                failure = await send()
                self.assertEqual(failure.status_code, 503)
                self.assertNotIn("private path", failure.text)
                self.assertEqual(list(Path(tmp).iterdir()), [])

    async def test_status_schema_docs_and_shutdown(self):
        self.assertEqual((await self.client.get("/health")).json(),
                         dict(status="ok", index_present=True, model_present=False))
        self.assertEqual((await self.client.get("/docs")).status_code, 200)
        paths = (await self.client.get("/openapi.json")).json()["paths"]
        self.assertEqual(set(paths), {"/health", "/health/ready", "/search", "/evidence/{evidence_id}", "/ask",
                                      "/reports/import", "/reports/scan", "/reports/run", "/reports/series",
                                      "/reports/series/ask", "/reports/series/pdf", "/reports/series/images",
                                      "/segment", "/ultrasound/plan",
                                      "/agent", "/sessions/{session}/history", "/measure", "/ultrasound/draft",
                                      "/vision", "/vision/ask", "/assistant/next", "/assistant/tools",
                                      "/assistant/studies","/assistant/studies/render","/assistant/studies/close","/assistant/slide-fields",
                                      "/assistant/pathology-block",
                                      "/assistant/route", "/assistant/box"})
        self.worker.complete.assert_not_called()

    async def test_block_route_requires_local_binary_data(self):
        url="/assistant/pathology-block"
        invalid=b"not a tissue field"
        self.assertEqual((await self.client.post(url,content=invalid)).status_code,403)
        headers={"X-Med-Evidence":"local"}
        self.assertEqual((await self.client.post(url,content=invalid,headers=headers)).status_code,415)
        headers["Content-Type"]="application/octet-stream"
        res=await self.client.post(url,content=invalid,headers=headers)
        self.assertEqual(res.status_code,422)
        self.assertNotIn(invalid,res.content)

    async def test_next_action_rejects_unapproved_inputs(self):
        body = dict(kind="image", question="观察图像", approved=["vision"])
        response = await self.client.post("/assistant/next", json=body)
        self.assertEqual(response.status_code, 403)
        for change in ({"approved": ["measure"]}, {"extra": "secret"},
                       {"observations": [{"name": "vision", "state": "ok", "text": "secret"}]}):
            response = await self.client.post("/assistant/next", json={**body, **change},
                                              headers={"X-Med-Evidence": "local"})
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("secret", response.text)

    async def test_image_draft_only_accepts_current_values(self):
        url = "/ultrasound/draft"
        payload = dict(components=1, selected=False, touches_edge=False,
                       measurement=dict(unit="px", long=15, short=10, area=150),
                       features=dict(ratio=0.7, mean=46.2, bright=0))
        for invalid in [dict(image="secret"), dict(notes="secret"), dict(components=0),
                        dict(measurement=None, features=None), dict(features=dict(ratio=1, mean=256, bright=1)),
                        dict(measurement=dict(unit="mm", long=1, short=None, area=8)),
                        dict(measurement=dict(unit="cm", long=1, short=1, area=8))]:
            r = await self.client.post(url, json={**payload, **invalid})
            self.assertEqual(r.status_code, 422)
            self.assertNotIn("secret", r.text)
        self.worker.complete.assert_not_called()

        def select(messages, schema):
            return json.dumps({k: spec["enum"][0] for k, spec in schema["properties"].items()})

        self.worker.complete.side_effect = select
        result = await self.client.post(url, json=payload)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertIn("150 px²", result.json()["description"])
        self.assertIn("亮点候选 0 处", result.json()["description"])
        self.assertIn("标定", result.json()["review"])
        payload.update(features=None, touches_edge=True,
                       measurement=dict(unit="mm", area=0.21, long=None, short=None))
        result = await self.client.post(url, json=payload)
        self.assertIn("未获得有效中心径线", result.json()["description"])
        self.assertIn("0.21 mm²", result.json()["description"])
        self.assertNotIn("亮点", result.json()["description"])
        self.assertIn("选框", result.json()["review"])
        payload.update(measurement=None, features=dict(ratio=1, mean=20, bright=None))
        result = await self.client.post(url, json=payload)
        self.assertIn("未筛查", result.json()["description"])
        self.assertNotIn("面积", result.json()["description"])

    async def test_image_draft_rejects_unsupported_model_output(self):
        data = dict(components=1, selected=False, touches_edge=False, measurement=None,
                    features=dict(ratio=1, mean=80, bright=1))
        for raw in ["{}", "null", '{"features":"修改读数","review":"错误内容"}',
                    '{"features":"x","features":"y","review":"z"}']:
            self.worker.complete.return_value = raw
            r = await self.client.post("/ultrasound/draft", json=data)
            self.assertEqual(r.status_code, 503)
            self.assertNotIn("错误内容", r.text)

    async def test_image_planning_is_text_only_and_bounded(self):
        url = "/ultrasound/plan"
        for body in [{"instruction": "  "}, {"instruction": "a" * 201},
                     {"instruction": "分割", "image": "ignored"}]:
            self.assertEqual((await self.client.post(url, json=body)).status_code, 422)
        result = await self.client.post(url, json={"instruction": "只查指南中微钙化的定义"})
        self.assertEqual(result.json()["tools"], ["search"])
        result = await self.client.post(url, json={"instruction": "不要分割，只测量大小"})
        self.assertTrue(result.json()["requires_mask"])
        result = await self.client.post(url, json={"instruction": "不要分割，提取灰度特征"})
        self.assertEqual(result.json()["tools"], ["features"])
        self.assertTrue(result.json()["requires_mask"])
        self.worker.complete.assert_not_called()
        self.worker.complete.return_value = '{"影像任务":"测量和特征","查文献":true}'
        result = await self.client.post(url, json={"instruction": "测量并提取特征，再查指南"})
        self.assertEqual(result.json(), {"tools": ["measure","features","search"],
                                         "selected_by": "model", "requires_mask": False})
        self.assertEqual(result.headers["cache-control"], "no-store")
        result = await self.client.post(url, json={"instruction": "提取特征和长径，不查指南"})
        self.assertNotIn("search", result.json()["tools"])

    async def test_image_invalid_plan_or_model_error(self):
        for raw in ['{}', 'null', '{"影像任务":"运行命令","查文献":false}',
                    '{"影像任务":"分割","查文献":1}', '{"影像任务":"分割","查文献":false,"args":{}}',
                    '{"影像任务":"分割","影像任务":"特征","查文献":false}',
                    '{"影像任务":"不支持","查文献":true}']:
            self.worker.complete.return_value = raw
            response = await self.client.post("/ultrasound/plan", json={"instruction": "测试"})
            self.assertEqual(response.status_code, 422)
        self.worker.complete.side_effect = TimeoutError("private")
        response = await self.client.post("/ultrasound/plan", json={"instruction": "分割"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private", response.text)

    async def test_search_and_show(self):
        data = (await self.client.post("/search", json={"question": QUESTION, "k": 1})).json()
        hit, = data["hits"]
        ref = hit["evidence_id"]
        quote = (await self.client.get("/evidence/" + ref)).json()
        self.assertEqual(quote, library.show(self.db, ref))
        self.assertEqual(quote["page"], 2)
        self.assertEqual((await self.client.get("/evidence/unknown")).status_code, 404)

    async def test_validation_rejects_override_and_bad_options(self):
        for fields in ({"k": True}, {"k": 21}, {"question": " "}, {"session": "../x"},
                       {"from_turn": 2}, {"allow_pages": [0]}, {"policy": "unknown"},
                       {"db": "private-path"}, {"llm": "private-path"}, {"max_steps": 23}):
            r = await self.client.post("/agent", json={"question": QUESTION, **fields})
            self.assertEqual(r.status_code, 422)
            self.assertNotIn("private-path", r.text)
        self.worker.complete.assert_not_called()

    async def test_ask_cites_original_and_handles_model_failures(self):
        self.worker.side_effect = ['{"sources":[1]}', TimeoutError(), qa.ModelUnavailable("private-path")]
        for status in (200, 504, 503):
            r = await self.client.post("/ask", json={"question": QUESTION})
            self.assertEqual(r.status_code, status)
            self.assertNotIn("private-path", r.text)
            if status == 200:
                self.assertEqual(r.json()["citations"][0]["page"], 2)

    async def test_ask_has_opt_in_supplementary_sources(self):
        self.worker.return_value = '{"sources":[2,1]}'
        body = dict(question=QUESTION, k=2)
        original = (await self.client.post("/ask", json=body)).json()
        self.assertEqual(len(original["citations"]), 2)
        result = (await self.client.post("/ask", json=dict(body, focus=True))).json()
        self.assertEqual(result["citations"], original["citations"][1:])
        link, = result["supplementary"]
        self.assertEqual(link["evidence_id"], original["citations"][0]["evidence_id"])
        self.assertNotIn("text", link)
        self.assertEqual(self.worker.call_count, 2)
        response = await self.client.post("/agent", json=dict(body, focus=True))
        self.assertEqual(response.status_code, 422)

    async def test_ask_reports_output_limit(self):
        self.worker.side_effect = qa.OutputLimit
        response = await self.client.post("/ask", json={"question": QUESTION})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], str(qa.OutputLimit()))

    async def test_session_history_and_page_filter(self):
        self.worker.complete.side_effect = [READ, ANSWER, READ, ANSWER]
        params = dict(question=QUESTION, session="demo", k=1)
        blocked = await self.client.post("/agent", json=dict(question=QUESTION, allow_pages=[]))
        self.assertEqual(blocked.json()["reason"], "page_denied")
        first = await self.client.post("/agent", json=params)
        self.assertEqual(first.json()["turn"], 1)
        follow = await self.client.post("/agent", json=dict(params, question="这种情况下还能输出平方毫米面积吗？"))
        self.assertEqual(follow.json()["from_turn"], 1)
        turns = (await self.client.get("/sessions/demo/history?answers=true")).json()["turns"]
        self.assertEqual(turns[-1]["answer"], follow.json()["answer"])
        self.assertFalse((await self.client.get("/sessions/other/history")).json()["turns"])

    async def test_session_conflict(self):
        with patch.object(sessions, "chat", side_effect=sessions.SessionConflict()):
            r = await self.client.post("/agent", json=dict(question=QUESTION, session="demo"))
        self.assertEqual(r.status_code, 409)

    async def test_mask_bytes_match_cli(self):
        for extra, spacing in (({}, None), ({"row_mm": 0.2, "col_mm": 0.5}, [0.2, 0.5])):
            r = await self.client.post("/measure", files=self.files, data={**self.form, **extra})
            self.assertEqual(r.json()["measurement"], measurement.measure(EXAMPLES / "mask.png", [32, 32], spacing))
        self.worker.complete.assert_not_called()

    async def test_mask_failure_keeps_facts(self):
        self.worker.complete.side_effect = TimeoutError()
        r = await self.client.post("/measure", files=self.files, data=dict(self.form, explain="true"))
        self.assertEqual(r.status_code, 504)
        self.assertEqual(r.json()["measurement"]["foreground_pixels"], 100)
        self.assertEqual(r.json()["reason"], "model_timeout")
        self.assertEqual(self.worker.complete.call_count, 2)

    async def test_invalid_upload(self):
        for extra in ({"row_mm": 1}, {"width": 0}, {"row_mm": -1, "col_mm": 1},
                      {"row_mm": "nan", "col_mm": 1}):
            r = await self.client.post("/measure", files=self.files, data={**self.form, **extra})
            self.assertEqual(r.status_code, 422)
        r = await self.client.post("/measure", files={"mask": ("x.png", b"invalid")}, data=self.form)
        self.assertEqual(r.status_code, 422)
        with patch.object(measurement, "MAX_MASK_BYTES", 10):
            r = await self.client.post("/measure", files=self.files, data=self.form)
            self.assertEqual(r.status_code, 413)

    async def test_missing_index_does_not_disable_measurement(self):
        self.db.rename(self.db.with_suffix(".moved"))
        r = await self.client.post("/search", json={"question": QUESTION})
        self.assertEqual(r.status_code, 503)
        self.assertNotIn(str(self.db), r.text)
        r = await self.client.post("/measure", files=self.files, data=dict(self.form, explain="true"))
        self.assertEqual(r.json()["reason"], "missing_index")
        self.assertEqual(r.json()["measurement"]["foreground_pixels"], 100)

    async def test_unusable_index_preserves_measurement(self):
        self.db.write_bytes(b"invalid index")
        r = await self.client.post("/measure", files=self.files, data=dict(self.form, explain="true"))
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["measurement"]["foreground_pixels"], 100)
        self.assertEqual(r.json()["reason"], "index_unavailable")

    async def test_parallel_model_calls_rejected_search_still_available(self):
        entered, release = Event(), Event()

        def slow_answer(messages):
            entered.set()
            self.assertTrue(release.wait(10))
            return '{"sources":[1]}'

        self.worker.side_effect = slow_answer
        params = dict(question=QUESTION)
        first = asyncio.create_task(self.client.post("/ask", json=params))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            second = await self.client.post("/agent", json=params)
            self.assertEqual(second.status_code, 429)
            self.assertEqual(second.headers["Retry-After"], "1")
            busy = await self.client.post("/measure", files=self.files, data=dict(self.form, explain="true"))
            self.assertEqual(busy.status_code, 429)
            self.assertEqual(busy.json()["measurement"]["foreground_pixels"], 100)
            self.assertEqual((await self.client.post("/search", json=params)).status_code, 200)
        finally:
            release.set()
            self.assertEqual((await first).status_code, 200)
        self.worker.complete.assert_not_called()

    async def test_serve_binds_loopback(self):
        with patch("sys.argv", ["med_evidence", "serve", "--port", "8123"]), patch("uvicorn.run") as run:
            main()
        self.assertEqual(run.call_args.kwargs["host"], "127.0.0.1")
        self.assertEqual(run.call_args.kwargs["port"], 8123)
