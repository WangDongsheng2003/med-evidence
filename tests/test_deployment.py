"""Exercise isolated launch settings, real SQLite reads and the managed demo."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from deploy import workbench
from med_evidence import runtime_config

try:
    import httpx
    from deploy import start
    from med_evidence import case_reliability, vision
except ImportError:
    start = None


class LauncherTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_settings_from_utf8_file_and_invalid_values(self):
        path = self.root/"workbench.toml"
        path.write_text('port=18024\ndocuments="测试库"\nvision="off"',encoding="utf8")
        cfg = runtime_config.Settings.load(path)
        self.assertEqual(cfg.port,18024)
        self.assertEqual(cfg.documents,"测试库")
        self.assertEqual(cfg.vision_port,8036)
        for invalid in ['port = true','port = 8036','vision = "remote"','port = -1','model_calls = 0',
                        'threads = 10000','database = ""','unknown = "value"','database = [']:
            path.write_text(invalid,encoding="utf8")
            with self.subTest(invalid),self.assertRaises(ValueError):
                runtime_config.Settings.load(path)

    def test_index_checks_never_create_or_overwrite(self):
        db = self.root/"absent.sqlite3"
        self.assertFalse(runtime_config.inspect_index(db)[0])
        self.assertFalse(db.exists())
        db.write_bytes(b"not an index")
        self.assertFalse(runtime_config.inspect_index(db)[0])
        self.assertEqual(db.read_bytes(),b"not an index")

    def test_stop_marker_is_bound_to_one_launcher(self):
        with workbench.instance(self.root) as token:
            (self.root/"launcher.stop").write_text("stale")
            self.assertFalse(workbench.requested(self.root,token))
            with self.assertRaises(RuntimeError):
                with workbench.instance(self.root):
                    self.fail("second instance acquired the same directory")
            (self.root/"launcher.stop").write_text(token)
            self.assertTrue(workbench.requested(self.root,token))
        self.assertFalse((self.root/"launcher.id").exists())
        with workbench.instance(self.root) as second:
            self.assertNotEqual(token,second)
            self.assertFalse(workbench.requested(self.root,second))

    def test_stale_marker_is_not_a_process_identifier(self):
        (self.root/"launcher.id").write_text("12345")
        with patch.object(workbench,"sleep") as sleep, patch.object(workbench,"say"):
            workbench.stop(self.root)
            sleep.assert_not_called()
        self.assertFalse((self.root/"launcher.id").exists())

    def test_dont_own_or_kill_an_existing_model(self):
        cfg = runtime_config.Settings()
        with patch.object(workbench,"available",return_value=False), \
             patch.object(workbench.subprocess,"Popen") as popen:
            child = workbench.launch_model(cfg,"test")
            self.assertIsNone(child)
            workbench.terminate(child)
            popen.assert_not_called()
        with patch.object(workbench,"read",side_effect=[
                dict(modalities={"vision":True}),dict(data=[{"id":"another"}])]):
            self.assertFalse(workbench.model_ready(cfg))

    def test_reject_busy_port_before_starting_any_process(self):
        with patch.object(workbench,"available",return_value=False), \
             patch.object(workbench.subprocess,"Popen") as popen:
            with self.assertRaisesRegex(RuntimeError,"端口"):
                workbench.serve(runtime_config.Settings(),"test",False)
            popen.assert_not_called()


@unittest.skipIf(start is None,"requires API dependencies")
class DeploymentTests(unittest.IsolatedAsyncioTestCase):
    async def test_managed_container_boot_and_restart(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            examples = Path("examples").resolve()
            model = data/"none.gguf"
            for version in range(2):
                app = start.application(data,examples,model,agent=True)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url="http://127.0.0.1") as client:
                    with patch.object(vision,"check",side_effect=vision.Unavailable("offline")) as probe:
                        result = (await client.get("/health/ready")).json()
                        self.assertTrue(result["ready"] and result["managed"])
                        probe.assert_not_called()
                        details = (await client.get("/health/ready?models=true")).json()
                        self.assertFalse(details["vision"])
                        self.assertTrue(details["ready"])
                        self.assertNotIn(tmp,str(details))
                    self.assertEqual(len((await client.get("/documents")).json()["documents"]),1)
                    self.assertIn("/assistant/mdt",(await client.get("/openapi.json")).json()["paths"])
                    if not version:
                        (data/"documents"/"keep.txt").write_text("untouched")
                    self.assertEqual((data/"documents"/"keep.txt").read_text(),"untouched")

    async def test_required_model_differentiates_readiness_from_liveness(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            bad = data/"broken.gguf"
            bad.write_bytes(b"invalid")
            app = start.application(data,Path("examples"),bad,require_model=True)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://127.0.0.1") as client:
                self.assertEqual((await client.get("/health")).status_code,200)
                res = await client.get("/health/ready")
                self.assertEqual(res.status_code,503)
                self.assertFalse(res.json()["generator"])
                self.assertFalse(res.json()["managed"])
                self.assertFalse(runtime_config.inspect_index(data/"demo.sqlite3",data)[0])

    def test_config_reaches_model_transport_and_per_case_limits(self):
        cfg = runtime_config.Settings(vision_port=18211,model_calls=7,read_seconds=2)
        with patch.object(runtime_config,"current",return_value=cfg),patch.object(vision,"HTTPConnection") as conn:
            conn.return_value.getresponse.return_value.status = 200
            conn.return_value.getresponse.return_value.read.return_value = b'{}'
            vision._exchange("/props")
            conn.assert_called_once_with("127.0.0.1",18211,timeout=2)
            policy = case_reliability.Policy(Mock(),Mock(),Mock(),{})
            self.assertEqual((policy.limits.model_calls,policy.limits.read_seconds),(7,2))
        with patch.object(runtime_config,"current",return_value=runtime_config.Settings(vision="off")), \
             patch.object(vision,"HTTPConnection") as conn:
            with self.assertRaises(vision.Unavailable):
                vision.check()
            conn.assert_not_called()
