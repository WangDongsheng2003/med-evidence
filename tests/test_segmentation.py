import asyncio
from hashlib import sha256
from threading import Event
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

AVAILABLE = all(find_spec(name) for name in ("fastapi", "httpx", "pymupdf"))
if AVAILABLE:
    from fastapi import FastAPI
    import httpx
    from med_evidence import measurement, segmentation


@unittest.skipUnless(AVAILABLE, "requires api and test extras")
class SegmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        app = FastAPI()
        self.ready = segmentation.mount(app, self.root)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"))
        self.url = "/segment?width=80&height=32"
        self.headers = {"Content-Type": "application/octet-stream", "X-Med-Evidence": "local"}
        self.pixels = bytes([255]) * (224 * 224)

    async def test_status_waits_for_capability_probe_but_does_not_queue_inference(self):
        loading,release = Event(),Event()
        def load():
            loading.set()
            release.wait(4)
        with patch.object(segmentation.Segmenter,"load",side_effect=load):
            probe = asyncio.create_task(asyncio.to_thread(self.ready))
            try:
                self.assertTrue(await asyncio.to_thread(loading.wait,2))
                busy = await self.client.post(self.url, headers=self.headers, content=self.pixels)
                self.assertEqual(busy.status_code,429)
                status = asyncio.create_task(self.client.get("/segment"))
                await asyncio.sleep(0.1)
                self.assertFalse(status.done())
            finally:
                release.set()
                await probe
            self.assertTrue((await status).json()["ready"])

    async def test_no_weights_or_wrong_hash(self):
        status = await self.client.get("/segment")
        self.assertFalse(status.json()["ready"])
        self.assertEqual(status.headers["cache-control"], "no-store")
        bad = self.root / "test.onnx"
        bad.write_bytes(b"invalid")
        (self.root / "model.sha256").write_text(sha256(b"other").hexdigest())
        self.assertIn("校验失败", (await self.client.get("/segment")).json()["message"])
        response = await self.client.post(self.url, headers=self.headers, content=self.pixels)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(str(self.root), response.text)
        (self.root / "extra.onnx").touch()
        self.assertIn("只保留一个", (await self.client.get("/segment")).json()["message"])

    async def test_input_limits_before_loading(self):
        with patch.object(segmentation.Segmenter, "load") as load:
            for url, data, headers, code in [
                (self.url, self.pixels, {}, 403),
                (self.url, self.pixels[:-1], self.headers, 422),
                (self.url, self.pixels + b"x", self.headers, 413),
                ("/segment?width=4097&height=4096", self.pixels, self.headers, 422),
                ("/segment?width=0&height=1", self.pixels, self.headers, 422),
            ]:
                response = await self.client.post(url, headers=headers, content=data)
                self.assertEqual(response.status_code, code)
            load.assert_not_called()

    @unittest.skipUnless(find_spec("numpy"), "requires numpy")
    async def test_threshold_orientation_and_measurement(self):
        import numpy as np
        data = np.zeros((1, 224, 224), dtype=np.float32)
        data[:, :112, :56] = 0.5
        with patch.object(segmentation.Segmenter, "load") as load:
            session = load.return_value
            session.get_inputs.return_value = [Mock()]
            session.run.return_value = [data]
            response = await self.client.post(self.url, headers=self.headers, content=self.pixels)
            self.assertEqual(response.headers["content-type"], "image/png")
            self.assertEqual(response.headers["cache-control"], "no-store")
            tensor, = session.run.call_args.args[1].values()
            self.assertEqual(tensor.shape, (1, 1, 224, 224))
            self.assertEqual(tensor.dtype, np.float32)
            self.assertTrue((tensor == 1).all())
            facts = measurement.measure(response.content, [32, 80])
            self.assertEqual(facts["foreground_pixels"], 320)
            self.assertIsNone(facts["area_mm2"])
            import pymupdf
            png = pymupdf.Pixmap(response.content)
            self.assertEqual(png.pixel(19, 15), (255,))
            self.assertEqual(png.pixel(20, 15), (0,))
            self.assertEqual(png.pixel(19, 16), (0,))
            scores = await self.client.post(self.url + "&probabilities=true",
                                            headers=self.headers, content=self.pixels)
            self.assertEqual(scores.headers["content-type"], "application/octet-stream")
            self.assertEqual(scores.headers["cache-control"], "no-store")
            np.testing.assert_array_equal(np.frombuffer(scores.content, dtype="<f4"), data.ravel())

    @unittest.skipUnless(find_spec("numpy"), "requires numpy")
    async def test_empty_and_invalid_predictions(self):
        import numpy as np
        with patch.object(segmentation.Segmenter, "load") as load:
            model = load.return_value
            model.get_inputs.return_value = [Mock()]
            for value in (np.nan, np.inf, -0.1, 1, 1.1):
                model.run.return_value = [np.full((1, 224, 224), value)]
                response = await self.client.post(self.url, headers=self.headers, content=self.pixels)
                self.assertEqual(response.status_code, 503)
            model.run.return_value = [np.zeros((1, 1, 224, 224))]
            response = await self.client.post(self.url, headers=self.headers, content=self.pixels)
            self.assertEqual(measurement.measure(response.content, [32, 80])["foreground_pixels"], 0)
