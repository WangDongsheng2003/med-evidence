import gzip
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch

try:
    import httpx
    import numpy as np
    import nibabel as nib
    from fastapi import FastAPI
    from PIL import Image
    from pydicom import Dataset, FileMetaDataset, uid
    from med_evidence import studies, volumes, assistant
except ImportError:
    httpx = None


def dicom(z, series=1, study=1, scout=False, inverted=False, mr=False):
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.TransferSyntaxUID = uid.ExplicitVRLittleEndian
    ds.SOPClassUID = uid.CTImageStorage
    ds.StudyInstanceUID = f"2.25.{study}"
    ds.SeriesInstanceUID = f"2.25.{study}.{series}"
    ds.SOPInstanceUID = uid.generate_uid()
    ds.PatientName = "Synthetic^Hidden"
    ds.PatientID = "NotForPreview"
    ds.Modality = "CT"
    ds.ImageType = ["ORIGINAL","PRIMARY","LOCALIZER" if scout else "AXIAL"]
    ds.InstanceNumber = 100-z
    ds.ImageOrientationPatient = [1,0,0,0,1,0]
    ds.ImagePositionPatient = [0,0,z]
    ds.PixelSpacing = [.8,.7]
    ds.Rows, ds.Columns = 160,192
    ds.BitsAllocated = ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 0
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME1" if inverted else "MONOCHROME2"
    ds.RescaleSlope,ds.RescaleIntercept = 2,-1000
    if mr:
        ds.SOPClassUID = uid.MRImageStorage
        ds.Modality = "MR"
        del ds.RescaleSlope, ds.RescaleIntercept
    ds.WindowCenter,ds.WindowWidth = 0,2000
    y,x = np.indices((ds.Rows,ds.Columns))
    pixels = np.where((x-78-z)**2+(y-75)**2 < (36+z)**2,700,50+z)
    ds.PixelData = pixels.astype("<u2").tobytes()
    buf = BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def nifti():
    x,y,z = np.indices((176,144,14))
    v = ((x-84)**2+(y-70)**2+40*(z-6)**2)
    arr = np.where(v<2400,2000-v//3,100*z).astype(np.int16)
    img = nib.Nifti1Image(arr, np.diag([.4,.6,1.5,1]))
    img.header.set_xyzt_units("mm")
    return img.to_bytes()


@unittest.skipIf(httpx is None,"requires api extras")
class Studies(unittest.IsolatedAsyncioTestCase):
    def test_plane_metadata_and_guards(self):
        for kwargs,label in [({},"DICOM PixelSpacing"),({"mr":True},"DICOM PixelSpacing"),({"scout":True},None)]:
            self.assertEqual(volumes.parse([dicom(2,**kwargs)],False)[0].info()["calibration"],label)
        ds=Dataset()
        ds.Modality="US"
        ds.Rows,ds.Columns=48,64
        reg=Dataset()
        reg.RegionSpatialFormat=reg.RegionDataType=1
        reg.RegionLocationMinX0=reg.RegionLocationMinY0=0
        reg.RegionLocationMaxX1,reg.RegionLocationMaxY1=63,47
        reg.PhysicalUnitsXDirection=reg.PhysicalUnitsYDirection=3
        reg.PhysicalDeltaX,reg.PhysicalDeltaY=.02,-.05
        ds.SequenceOfUltrasoundRegions=[reg]
        pitch=[None,None]
        self.assertTrue(volumes.planar_calibration([ds],"US",pitch,False))
        self.assertEqual(pitch,[.5,.2])
        ds.PixelSpacing=[.1,.1]
        self.assertIsNone(volumes.planar_calibration([ds],"US",[.1,.1],False))
        reg.RegionLocationMaxX1=61
        self.assertIsNone(volumes.us_spacing(ds))
        reg.RegionLocationMaxX1=63
        ds.SequenceOfUltrasoundRegions=[reg,reg]
        self.assertIsNone(volumes.us_spacing(ds))
        self.assertIsNone(volumes.planar_calibration([ds],"DX",[.1,.1],False))

    async def asyncSetUp(self):
        app = FastAPI()
        studies.mount(app,Path("missing.db"),Path("missing.gguf"),lambda:False)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),base_url="http://localhost",
            headers={"X-Med-Evidence":"local"}))
        self.url = "/assistant/studies"

    async def upload(self,*blobs,nifti=False):
        return await self.client.post(self.url, params={"nifti":nifti},
            headers={"Content-Type":"application/octet-stream"},
            content=b"".join(len(b).to_bytes(4,"little")+b for b in blobs))

    async def test_sort_spacing_rescale_and_invert(self):
        stack, = volumes.parse([dicom(i) for i in (4,0,2)],False)
        self.assertEqual(stack.info()["spacing"],[.8,.7,2])
        self.assertEqual(list(stack.pixels[:,0,0]),[-900,-896,-892])
        inverse, = volumes.parse([dicom(0,inverted=True)],False)
        image = Image.open(BytesIO(inverse.render(0,0,2000,256)))
        self.assertGreater(image.getpixel((0,0)),image.getpixel((78,75)))

    async def test_multiple_series_gaps_and_privacy(self):
        result = await self.upload(dicom(0,2,scout=True),dicom(0),dicom(2),dicom(5))
        self.assertEqual(result.status_code,200,result.text)
        self.assertNotIn("Synthetic",result.text)
        self.assertNotIn("NotForPreview",result.text)
        series = result.json()["series"]
        self.assertEqual([s["count"] for s in series],[3,1])
        self.assertIn("不均匀",series[0]["warnings"][0])
        self.assertIsNone(series[0]["spacing"][2])

    async def test_mri_geometry_without_ct_conversion(self):
        study, = volumes.parse([dicom(i,mr=True) for i in reversed(range(8))],False)
        self.assertEqual(study.modality,"MR")
        self.assertEqual(study.spacing,[.8,.7,1.0])
        self.assertTrue(np.allclose(study.axes,np.diag([-1,-1,1])))
        self.assertEqual(study.pixels[0,0,0],50)
        incomplete, = volumes.parse([dicom(i,mr=True) for i in (0,1,3)],False)
        self.assertIsNone(incomplete.axes)

    async def test_invalid_mixed_and_duplicate(self):
        raw = dicom(0)
        for files in [(raw,raw),(raw,dicom(1,study=2)),(b"broken",),(raw[:-80],)]:
            self.assertEqual((await self.upload(*files)).status_code,422)
        self.assertEqual((await self.upload(b"bad",nifti=True)).status_code,422)

    async def test_nifti_and_bounded_render(self):
        raw = nifti()
        a = volumes.nifti(raw)[0]
        self.assertEqual(a.pixels.shape,(14,144,176))
        np.testing.assert_allclose(a.spacing,[.6,.4,1.5])
        r = await self.upload(gzip.compress(raw),nifti=True)
        self.assertEqual(r.status_code,200,r.text)
        body = dict(token=r.json()["token"],series=0,index=3,center=900,width=2000,tool="montage")
        async def render(**changes):
            return await self.client.post(self.url+"/render",json={**body,**changes})
        images = (await render()).json()["images"]
        self.assertEqual(len(images),9)
        self.assertEqual([images[0]["index"],images[-1]["index"]],[0,13])
        self.assertEqual((await render(tool="slice")).json()["images"][0]["index"],3)
        for invalid in [dict(index=14),dict(width=0),dict(series=1),dict(tool="measure")]:
            self.assertEqual((await render(**invalid)).status_code,422)
        await self.client.post(self.url+"/close",json={"token":body["token"]})
        self.assertEqual((await render()).status_code,410)

    async def test_permissions_and_status(self):
        with patch.object(studies.vision,"check",side_effect=studies.vision.Unavailable):
            states = (await self.client.get("/assistant/tools")).json()["tools"]
        by_id = {s["id"]:s for s in states}
        self.assertTrue(by_id["slice"]["ready"])
        self.assertFalse(by_id["vision"]["ready"])
        self.assertFalse(by_id["measure"]["ready"])
        with self.assertRaises(ValueError):
            assistant.Decision(question="q",kind="study",approved=["segment"])
        with self.assertRaises(ValueError):
            assistant.Decision(question="q",kind="image",approved=["quality"])
        res = await self.client.get("/assistant/tools",headers={"X-Med-Evidence":"other"})
        self.assertEqual(res.status_code,403)

