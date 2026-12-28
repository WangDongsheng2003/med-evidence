import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    from fastapi import HTTPException
    from med_evidence import routing as r
except ImportError:
    r = None


@unittest.skipIf(r is None,"requires api extras")
class RouteTests(unittest.TestCase):
    def setUp(self):
        self.preview = r.Preview(width=1,height=1,rgb=base64.b64encode(b"abc").decode())
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.worker = self.root/"worker.py"
        self.worker.touch()
        self.enterContext(patch.object(r,"WORKER",self.worker))
        self.enterContext(patch.object(r,"MODEL",self.root))

    def test_metadata_even_without_adapter(self):
        self.worker.unlink()
        result = r.classify(self.preview,{"Modality":"US","SeriesDescription":"private"})
        self.assertEqual(result["axes"]["modality"]["label"],"超声")
        self.assertNotIn("private",str(result))
        self.assertFalse(r.classify(self.preview,{})["axes"])

    def test_incomplete_or_wrong_model_never_receives_pixels(self):
        with patch.object(r,"invoke",return_value={"route":{}}) as call:
            self.assertIn("待补齐",r.classify(self.preview,{})["note"])
            call.assert_called_with({},None)
            for name in r.FILES:
                target = self.root/name
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(b"incomplete")
            self.assertIn("校验",r.classify(self.preview,{})["note"])
            call.assert_called_with({},None)

    def test_priority_and_whitelist(self):
        axes = dict(modality=dict(label="ultrasound",source="biomedclip_zero_shot",confidence=.9),
                    body_region=dict(label="chest_lung",source="biomedclip_zero_shot",confidence=.8),
                    view=dict(label="private",source="metadata"))
        with patch.object(r,"status",return_value=""), patch.object(r,"invoke",return_value={"route":axes}):
            result = r.classify(self.preview,{"Modality":"CT"})["axes"]
        self.assertEqual(result["modality"]["code"],"ct")
        self.assertEqual(result["body_region"]["score"],.8)
        self.assertNotIn("view",result)

    def test_invalid_preview(self):
        with self.assertRaises(HTTPException):
            r.classify(r.Preview(width=2,height=1,rgb="YWJj"),{})

