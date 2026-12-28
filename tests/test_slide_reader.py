import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from med_evidence import mri


class ModelBundleTests(unittest.TestCase):
    def test_compatible_zip_bad_profile_and_partial_archive(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/mri.ZIP_NAME
            self.assertIn(mri.ZIP_NAME,mri.status(path))
            for step in (3,6):
                config=dict(normalization_schemes=["ZScoreNormalization"],spacing=[step]*3)
                plan=dict(transpose_forward=[0,1,2],configurations={"3d_fullres":config})
                root=mri.ROOT+"/test__3d_fullres/"
                with ZipFile(path,"w") as out:
                    out.writestr(root+"dataset.json",json.dumps({"labels":{"background":0,"example":1}}))
                    out.writestr(root+"plans.json",json.dumps(plan))
                    out.writestr(root+"fold_0/checkpoint_final.pth",b"test-data-only")
                if step==3:
                    self.assertFalse(mri.status(path))
                    self.assertEqual(mri.entries(path,True)[-1],b"test-data-only")
                else:
                    with self.assertRaises(ValueError):
                        mri.entries(path)
            path.write_bytes(b"incomplete")
            self.assertTrue(mri.status(path))


class SlideTests(unittest.TestCase):
    def test_only_primary_tiff_center_leaves_reader(self):
        import base64
        import io
        try:
            from med_evidence import slide_reader
            from PIL import Image
        except ImportError:
            self.skipTest("requires API and Pillow")
        primary=Image.new("RGB",(400,400),"white")
        primary.putpixel((88,88),(10,20,30))
        aux=Image.new("RGB",(800,800),"red")
        raw=io.BytesIO()
        primary.save(raw,"TIFF",save_all=True,append_images=[aux,primary])
        block=slide_reader.read_block(raw.getvalue())
        self.assertEqual(set(block),{"width","height","x","y","rgb"})
        self.assertEqual((block["x"],block["y"]),(88,88))
        self.assertEqual(base64.b64decode(block["rgb"]),primary.crop((88,88,312,312)).tobytes())
        with self.assertRaises(ValueError):
            slide_reader.read_block(b"invalid")
        for img in [aux,Image.new("RGB",(223,400)),Image.new("L",(400,400))]:
            buf=io.BytesIO()
            img.save(buf,"TIFF")
            with self.assertRaises(ValueError):
                slide_reader.read_block(buf.getvalue())

    def test_native_fields_bounds_and_uniform_rejection(self):
        try:
            from med_evidence import slide_reader, histology
            import numpy as np
            import tifffile
        except ImportError:
            self.skipTest("requires API and test dependencies")
        if not slide_reader.available():
            self.skipTest("requires slides extra")
        pixels=np.indices((512,768)).sum(axis=0).astype(np.uint8)
        rgb=np.repeat(pixels[:,:,None],3,axis=2)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"sample.tif"
            def read(data):
                tifffile.imwrite(path,data,photometric="rgb",tile=(128,128),metadata=None)
                return slide_reader.sample(path)
            result=read(rgb)
            tiles=result["tiles"]
            self.assertEqual(len(tiles),6)
            args=dict(confirmed_he=True,anchor=0,width=result["width"],height=result["height"],
                      tiles=[t["rgb"] for t in tiles],origins=[[t["x"],t["y"]] for t in tiles])
            plan=histology.Plan(**args)
            self.assertEqual(plan.positions(),args["origins"])
            for x,y in plan.positions():
                self.assertTrue(0<=x<=768-224 and 0<=y<=512-224)
            args["origins"][0][0]=768
            with self.assertRaises(ValueError):
                histology.Plan(**args)
            with self.assertRaises(ValueError):
                read(np.zeros_like(rgb))
