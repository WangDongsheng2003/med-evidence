import base64
import json
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

AVAILABLE = all(find_spec(name) for name in ("fastapi", "httpx", "uvicorn", "python_multipart"))
if AVAILABLE:
    import httpx
    import pymupdf
    from med_evidence import library, vision
    from med_evidence.api import create_app

HEADERS = {"X-Med-Evidence": "local"}
INPUT = dict(question="像素间距缺失时保留什么？", width=2, height=1, rgb="AQIDBAUG")
READY = [{"modalities": {"vision": True}}, {"data": [{"id": "med-evidence-vision"}]}]


@skipUnless(AVAILABLE, "install the api and test extras")
class VisionTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = root / "test.db"
        library.sync(db, Path(__file__).resolve().parents[1] / "examples")
        app = create_app(db, root / "unused")
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"))
        self.exchange = self.enterContext(patch("med_evidence.vision._exchange"))

    async def ask(self, **fields):
        return await self.client.post("/vision/ask", headers=HEADERS, json={**INPUT, **fields})

    async def test_screen_and_payload(self):
        self.exchange.side_effect = READY + [{"choices": [
            {"message": {"content": "样例响应"}, "finish_reason": "stop"}]}]
        result = await self.ask(lookup=True, cropped=True, outline=True,
            facts=dict(components=1, selected=False, touches_edge=False, features=None,
                       measurement=dict(area=23.0, unit="px", long=None, short=None)),
            history=[dict(question="上轮", answer="上一条")])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(result.json()["answer"], "样例响应")
        self.assertTrue(result.json()["hits"])
        path, body = self.exchange.call_args.args
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["messages"][1]["content"], "上轮")
        image, text = body["messages"][-1]["content"]
        url = image["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/png;base64,"))
        self.assertEqual(pymupdf.Pixmap(base64.b64decode(url.split(",")[1])).samples, bytes(range(1,7)))
        self.assertIn("框内区域", text["text"])
        self.assertIn("23.0", text["text"])
        self.assertNotIn(".pdf", text["text"])

    async def test_generated_dimensions_do_not_replace_tool_readings(self):
        for content in ("面积约1.21平方厘米", "十二毫米", "6.2 **cm**", "５㎜", "200 px²", "0.02 m"):
            self.exchange.side_effect = READY + [{"choices": [
                {"message": {"content": content}, "finish_reason": "stop"}]}]
            result = await self.ask()
            self.assertIn("已拦截", result.json()["answer"])
            self.assertNotIn(content, result.json()["answer"])
        self.assertEqual(vision.observation("中央比周围暗。"), "中央比周围暗。")

    async def test_invalid_images_never_forwarded(self):
        result = await self.client.post("/vision/ask", json=INPUT)
        self.assertEqual(result.status_code, 403)
        for item in [dict(question="  "), dict(width=673), dict(height=32),
                     dict(rgb="****"), dict(rgb="file:///secret"), dict(width=True),
                     dict(history=[dict(question="a", answer="b")]*4), dict(url="http://example.invalid")]:
            self.assertEqual((await self.ask(**item)).status_code, 422)
        result = await self.client.post("/vision/ask", headers={**HEADERS,"Content-Type":"application/json"},
                                        content=b"A"*(vision.LIMIT+1))
        self.assertEqual(result.status_code, 413)
        self.exchange.assert_not_called()

    async def test_no_forwarding_to_wrong_model(self):
        self.exchange.return_value = {"modalities": {"vision": False}}
        self.assertFalse((await self.client.get("/vision")).json()["ready"])
        self.exchange.side_effect = [READY[0], {"data":[{"id":"text-only"}]}]
        self.assertEqual((await self.ask()).status_code, 503)
        self.assertTrue(all(len(call.args) == 1 for call in self.exchange.call_args_list))

    async def test_truncated_response_and_recovery(self):
        self.exchange.side_effect = READY + [{"choices":[
            {"message":{"content":"partial"},"finish_reason":"length"}]}] + READY + [
            {"choices":[{"message":{"content":"complete"},"finish_reason":"stop"}]}]
        first = await self.ask()
        self.assertEqual(first.status_code, 503)
        self.assertNotIn("partial", first.text)
        second = (await self.ask()).json()
        self.assertEqual(second["answer"], "complete")
        self.assertEqual(second["hits"], [])


@skipUnless(AVAILABLE, "install the api and test extras")
class TransportTests(IsolatedAsyncioTestCase):
    def test_loopback_http_and_redirect_rejection(self):
        calls = []

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                calls.append(self.path)
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/unexpected")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(READY[0 if self.path == "/props" else 1]).encode())

            def do_POST(self):
                calls.append(self.path)
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                png = data["messages"][-1]["content"][0]["image_url"]["url"]
                result = str(len(base64.b64decode(png.split(",")[1])))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"choices":[{"message":{"content":result},
                                                        "finish_reason":"stop"}]}).encode())

        with HTTPServer(("127.0.0.1", 0), Stub) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval":0.01}, daemon=True)
            thread.start()
            try:
                def connect(host, port, timeout):
                    self.assertEqual((host, port), ("127.0.0.1", 8036))
                    return HTTPConnection(host, server.server_port, timeout=timeout)

                with patch.object(vision, "HTTPConnection", side_effect=connect):
                    result = vision.answer(vision.ImageQuestion(**INPUT), None, None, False)
                    self.assertGreater(int(result["answer"]), 32)
                    with self.assertRaises(vision.Unavailable):
                        vision._exchange("/redirect")
                self.assertEqual(calls, ["/props","/v1/models","/v1/chat/completions","/redirect"])
            finally:
                server.shutdown()
                thread.join()
