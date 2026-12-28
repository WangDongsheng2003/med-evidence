"""Bounded grayscale research previews. No filename or patient tags in results."""
from collections import defaultdict
from dataclasses import dataclass
import gzip
import io
import math

import nibabel as nib
import numpy as np
from PIL import Image
import pydicom

LIMIT = 128 * 1024**2
VOXELS = 48 * 1024**2


class InvalidStudy(ValueError):
    pass


def check_shape(shape):
    if (len(shape) != 3 or min(shape) < 1 or max(shape) > 8192 or
            math.prod(shape) > VOXELS or shape[1] * shape[2] > 8 * 1024**2):
        raise InvalidStudy("影像维度超限，仅支持二维或三维灰度数据，最多 48 Mi 个像素。")


@dataclass
class Stack:
    pixels: np.ndarray
    modality: str
    spacing: list
    order: str
    warnings: list
    invert: bool = False
    scout: bool = False
    window: tuple | None = None
    routing_tags: dict | None = None
    # Maps column, row, slice directions to RAS. Do not keep a patient origin.
    axes: np.ndarray | None = None
    calibration: str | None = None

    def info(self):
        data = self.pixels
        notices = list(self.warnings)
        if None in self.spacing[:2]:
            notices.append("缺少可靠的平面像素间距。")
        if self.scout:
            notices.append("疑似定位像，请检查序列选择。")
        if not np.isfinite(data).all():
            notices.append("存在非有限值，预览中已替换。")
        blank = np.count_nonzero(np.ptp(data,axis=(1,2)) == 0)
        if blank:
            notices.append(f"有 {blank} 层灰度恒定，请核对是否为空白层。")
        sample = data.reshape(-1)[::max(1, data.size // 250000)]
        sample = sample[np.isfinite(sample)]
        if not len(sample):
            raise InvalidStudy("没有可显示的有限像素。")
        low, high = np.percentile(sample, [1, 99])
        if high <= low:
            low, high = float(sample.min()), float(sample.max())
            notices.append("抽样灰度变化很小，请检查空白层或调整窗宽。")
        center, width = self.window or ((low+high)/2, max(1e-6, high-low))
        count, height, width_px = data.shape
        return dict(modality=self.modality, count=count, height=height, width=width_px,
                    spacing=self.spacing, order=self.order, warnings=notices, calibration=self.calibration,
                    center=float(center), width_window=float(width))

    def render(self, index, center, width, side):
        if not 0 <= index < len(self.pixels):
            raise InvalidStudy("切片编号超出范围。")
        plane = self.pixels[index].astype(np.float64)
        valid = np.isfinite(plane)
        plane = np.clip((plane - center) / width + .5, 0, 1)
        if self.invert:
            plane = 1 - plane
        plane[~valid] = 0
        image = Image.fromarray(np.rint(plane * 255).astype(np.uint8))
        image.thumbnail((side, side), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, format="PNG")
        return out.getvalue()


def nifti(raw):
    if raw.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw = stream.read(LIMIT+1)
    if len(raw) > LIMIT:
        raise InvalidStudy("NIfTI 解压后不能超过 128 MiB。")
    # Parse the fixed header only. Do not follow extensions or paired file paths.
    header = nib.Nifti1Header(raw[:348], check=False)
    if raw[344:348] != b"n+1\x00" or int(header["sizeof_hdr"]) != 348:
        raise InvalidStudy("请选择单文件 NIfTI-1 格式的 .nii 或 .nii.gz。")
    shape = header.get_data_shape()
    flat = len(shape) == 2
    if flat:
        shape += (1,)
    check_shape(shape[::-1])
    dtype = header.get_data_dtype()
    offset = int(header["vox_offset"])
    if (dtype.kind not in "iuf" or offset < 352 or
            offset+math.prod(shape)*dtype.itemsize > len(raw)):
        raise InvalidStudy("NIfTI 像素类型不支持或数据不完整。")
    data = np.frombuffer(raw, dtype, math.prod(shape), offset).reshape(shape[::-1])
    slope, intercept = header.get_slope_inter()
    pixels = data.astype(np.float32)
    if slope is not None:
        pixels *= slope
        pixels += intercept
    units = {"meter":1000, "mm":1, "micron":.001}.get(header.get_xyzt_units()[0])
    zoom = [float(x) for x in header["pixdim"][1:4]]
    spacing = [z*units if units and math.isfinite(z) and z>0 else None
               for z in (zoom[1], zoom[0], zoom[2])]
    if flat:
        spacing[2] = None
    axes = None
    if all(spacing) and (header["sform_code"]>0 or header["qform_code"]>0):
        try:
            affine = header.get_best_affine()
            axes = affine[:3,:3] / zoom
        except (ValueError, ArithmeticError, nib.spatialimages.HeaderDataError):
            pass
    calibration = None
    if all(spacing[:2]) and (header["sform_code"]>0 or header["qform_code"]>0):
        try:
            plane = header.get_best_affine()[:3,:2] / zoom[:2]
            if np.allclose(plane.T @ plane,np.eye(2),atol=1e-4):
                calibration = "NIfTI pixdim"
        except (ValueError, ArithmeticError, nib.spatialimages.HeaderDataError):
            pass
    return [Stack(pixels, "NIfTI", spacing, "文件第三轴", ["按存储方向显示，未重排解剖方位。"],
                  axes=axes,calibration=calibration)]


def numbers(ds, key, length):
    try:
        values = np.array(ds.get(key), dtype=float)
        if values.shape == (length,) and np.isfinite(values).all():
            return values
    except (TypeError, ValueError):
        pass
    return None


def window_of(ds):
    def first(value):
        return float(value[0] if isinstance(value, pydicom.multival.MultiValue) else value)
    try:
        c, w = first(ds.WindowCenter), first(ds.WindowWidth)
        if math.isfinite(c) and math.isfinite(w) and w > 0:
            return c, w
    except (AttributeError, ValueError, TypeError, IndexError):
        pass
    return None


def us_spacing(ds):
    """Accept only one full-frame, two-dimensional tissue region in cm."""
    regions = ds.get("SequenceOfUltrasoundRegions", [])
    if not regions or len(regions)!=1:
        return None
    region = regions[0]
    expected = dict(RegionSpatialFormat=1,RegionDataType=1,
                    PhysicalUnitsXDirection=3,PhysicalUnitsYDirection=3,
                    RegionLocationMinX0=0,RegionLocationMinY0=0,
                    RegionLocationMaxX1=ds.Columns-1,RegionLocationMaxY1=ds.Rows-1)
    if any(region.get(k)!=v for k,v in expected.items()):
        return None
    try:
        values = [abs(float(region.get("PhysicalDelta"+k)))*10 for k in "YX"]
        return values if all(math.isfinite(v) and v>0 for v in values) else None
    except (TypeError,ValueError):
        return None


def planar_calibration(rows, modality, spacing, scout):
    if scout or any(d.get("Modality")!=modality or int(d.get("NumberOfFrames",1))!=1
                    or "PerFrameFunctionalGroupsSequence" in d or "SharedFunctionalGroupsSequence" in d
                    for d in rows):
        return None
    if modality in ("CT","MR") and all(spacing):
        return "DICOM PixelSpacing"
    if modality=="US":
        pitches = [us_spacing(d) for d in rows]
        if any(p is None or not np.allclose(p,pitches[0],atol=1e-6) for p in pitches):
            return None
        if any("PixelSpacing" in d and (not all(spacing) or not np.allclose(spacing,pitches[0],atol=1e-6))
               for d in rows):
            return None
        spacing[:] = pitches[0]
        return "DICOM 超声区域"
    return None


def dicom_series(rows):
    first = rows[0]
    notes = []
    mono = first.PhotometricInterpretation
    orientation = numbers(first, "ImageOrientationPatient", 6)
    positions = [numbers(row, "ImagePositionPatient", 3) for row in rows]
    scale = numbers(first, "PixelSpacing", 2)
    spacing = list(scale) if scale is not None and min(scale)>0 else [None,None]
    step = None
    if len(rows)>1 and any(int(d.get("NumberOfFrames",1)) != 1 for d in rows):
        raise InvalidStudy("请单独选择一份多帧 DICOM。")
    for row in rows:
        if (row.Rows, row.Columns, row.PhotometricInterpretation) != (first.Rows, first.Columns, mono):
            raise InvalidStudy("同序列内像素尺寸或灰度模式不一致，请拆分文件。")
        for key, ref, size in [("ImageOrientationPatient",orientation,6),("PixelSpacing",scale,2)]:
            value = numbers(row,key,size)
            if (value is None) != (ref is None) or (ref is not None and not np.allclose(value,ref,atol=1e-4)):
                raise InvalidStudy("同序列内方向或像素间距不一致，请检查文件。")
    if len(rows)==1:
        order = "文件帧序"
        if int(first.get("NumberOfFrames",1))>1:
            notes.append("多帧按文件顺序显示，帧序不能视为已确认的空间层序。")
    elif orientation is not None and all(p is not None for p in positions):
        normal = np.cross(orientation[:3],orientation[3:])
        if not np.isclose(np.linalg.norm(normal),1,atol=.001):
            raise InvalidStudy("序列方向向量无效。")
        coords = np.dot(positions,normal)
        rows = [rows[i] for i in np.argsort(coords, kind="stable")]
        delta = np.diff(np.sort(coords))
        order = "空间位置"
        if np.min(delta)<1e-4:
            notes.append("存在重复层位，可能包含不同时间点。")
        elif not np.allclose(delta,delta[0],rtol=.02,atol=.001):
            notes.append("层间距不均匀，请检查是否缺层。")
        else:
            step = float(np.median(delta))
    else:
        rows.sort(key=lambda ds:int(ds.get("InstanceNumber") or 0))
        order = "实例号或导入顺序"
        notes.append("空间信息不完整，无法核实层序与层间距。")
    if any(d.get("BurnedInAnnotation")=="YES" for d in rows):
        notes.append("标记为含有烧录文字，需核对脱敏情况。")
    planes = []
    for row in rows:
        a = row.pixel_array.astype(np.float32)
        a *= float(row.get("RescaleSlope",1))
        a += float(row.get("RescaleIntercept",0))
        planes.append(a.reshape((-1, row.Rows, row.Columns)))
    modality = str(first.get("Modality",""))
    if modality not in {"CT","MR","US","CR","DX","RF","PT","NM","MG","XA","OT","SC"}:
        modality = "DICOM"
    scout = any(k in str(d.get("ImageType","")).upper() for d in rows for k in ("LOCALIZER","SCOUT"))
    calibration = planar_calibration(rows,modality,spacing,scout)
    tags = {key:str(first.get(key,"")).strip()[:128] for key in
            ("BodyPartExamined","StudyDescription","SeriesDescription","ViewPosition")}
    axes = None
    mr = modality=="MR" and all(d.get("Modality")=="MR" for d in rows)
    if step and (mr or (modality=="CT" and all(d.get("Modality")=="CT" and
            d.get("RescaleType","HU")=="HU" and d.get("RescaleSlope") is not None and
            d.get("RescaleIntercept") is not None for d in rows))):
        # Tilted stacks require a true affine resample, not just sorting slices.
        offsets = np.asarray(positions)-positions[0]
        if np.allclose(offsets, np.outer(offsets@normal,normal), atol=.05):
            axes = np.diag([-1,-1,1]) @ np.column_stack((orientation[:3],orientation[3:],normal))
    return Stack(planes[0] if len(planes)==1 else np.concatenate(planes), modality, [*spacing,step], order, notes,
                 mono=="MONOCHROME1", scout, window_of(first), dict(tags,Modality=modality),axes,calibration)


def parse(blobs, is_nifti):
    if is_nifti:
        if len(blobs)!=1:
            raise InvalidStudy("一次只能选择一份 NIfTI。")
        return nifti(blobs[0])
    groups = defaultdict(list)
    seen, studies = set(), set()
    total = 0
    for raw in blobs:
        source = io.BytesIO(raw)
        pydicom.filereader.read_preamble(source, force=False)
        syntax = pydicom.filereader._read_file_meta_info(source).TransferSyntaxUID
        if syntax not in (pydicom.uid.ExplicitVRLittleEndian, pydicom.uid.ImplicitVRLittleEndian,
                          pydicom.uid.ExplicitVRBigEndian):
            raise InvalidStudy("仅支持未压缩 DICOM，请先在本机转换后再试。")
        ds = pydicom.dcmread(io.BytesIO(raw))
        if (ds.SamplesPerPixel!=1 or ds.PhotometricInterpretation not in ("MONOCHROME1","MONOCHROME2")
                or ds.BitsAllocated not in (8,16,32) or "PixelData" not in ds):
            raise InvalidStudy("仅支持带原始灰度像素的 DICOM。")
        shape = (int(ds.get("NumberOfFrames",1)),ds.Rows,ds.Columns)
        check_shape(shape)
        total += math.prod(shape)
        if total>VOXELS or len(ds.PixelData) not in (math.prod(shape)*ds.BitsAllocated//8,
                                                      math.prod(shape)*ds.BitsAllocated//8+1):
            raise InvalidStudy("数据超限或像素长度与影像尺寸不符。")
        if len(blobs)>1:
            if not all(ds.get(k) for k in ("StudyInstanceUID","SeriesInstanceUID","SOPInstanceUID")):
                raise InvalidStudy("缺少检查或序列标识，请单独查看文件。")
            studies.add((ds.StudyInstanceUID, ds.get("PatientID","")))
            if len(studies)>1 or ds.SOPInstanceUID in seen:
                raise InvalidStudy("请仅选择同一次检查的文件，并移除重复实例。")
            seen.add(ds.SOPInstanceUID)
        groups[ds.get("SeriesInstanceUID","")].append(ds)
    return sorted((dicom_series(rows) for rows in groups.values()),
                  key=lambda s:(s.scout, -len(s.pixels), -s.pixels.size))

