"""Consent-bound radiology tools. The service owns all paths and voxel data."""
import base64
import hashlib
import io
import json
import math
import os
import subprocess
import time
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import assistant, routing, vision, mri

WORKER = Path(__file__).with_name("rad_worker.py").resolve()
CHECKPOINTS = {
    "cxr": ("torchxrayvision/chest.safetensors",
            "90a0bd9b716c24f9c458433d8367cd3af852a9012433ed03be4bbd85d5729952"),
    "lung": ("luna16/model_lung_nodule_ct_detection.pt",
             "b5e79231466adae93a6fe8e8594029e9add142914e223b879aa0343bb2402d01"),
}
DATASET_HASH = "e804e08ad8912e3a6f541741c8c78799d75acbd3f4f3f18ff5f211bbd3da961a"
PROFILES = {
    3: (297, "1e38e40356adc2706a662e365405a97f862d62a7da65f6bf81d025aee1b979ac",
        "d1cb3c15f53dc36fdb618e0f9082573d1f50b74a9b5fa73094ac8680845839f1"),
    6: (298, "3489323a4b759506ab46b489eb78b72142f2143aea6e6d828604d754bd7a9270",
        "bfd9ab6cfc0e094ced3aff7d7ad23e00e4d50376110b9fdfce0fbca5564c8ca8"),
}
XR_LABELS = ("肺不张","实变","浸润","气胸","水肿","肺气肿","纤维化","胸腔积液","肺炎",
             "胸膜增厚","心影增大","结节","肿块","疝","肺部病灶","骨折","肺部阴影","心纵隔影增宽")

# Localised display names in the pinned, 117-label segmentation vocabulary.
ANATOMY = (
    "背景 脾 右肾 左肾 胆囊 肝 胃 胰腺 右肾上腺 左肾上腺 左肺上叶 左肺下叶 右肺上叶 右肺中叶 右肺下叶 "
    "食管 气管 甲状腺 小肠 十二指肠 结肠 膀胱 前列腺 左肾囊肿 右肾囊肿 骶骨 S1椎骨"
).split() + [f"{region}{i}椎骨" for region,n in (("L",5),("T",12),("C",7)) for i in range(n,0,-1)] + (
    "心脏 主动脉 肺静脉 头臂干 右锁骨下动脉 左锁骨下动脉 右颈总动脉 左颈总动脉 左头臂静脉 "
    "右头臂静脉 左心耳 上腔静脉 下腔静脉 门静脉及脾静脉 左髂动脉 右髂动脉 左髂静脉 右髂静脉 "
    "左肱骨 右肱骨 左肩胛骨 右肩胛骨 左锁骨 右锁骨 左股骨 右股骨 左髋骨 右髋骨 脊髓 "
    "左臀大肌 右臀大肌 左臀中肌 右臀中肌 左臀小肌 右臀小肌 左背深肌 右背深肌 左髂腰肌 右髂腰肌 脑 颅骨"
).split() + [f"{side}第{i}肋" for side in "左右" for i in range(1,13)] + ["胸骨","肋软骨"]


class Problem(Exception):
    """A fixed, non-identifying message suitable for the user."""


class GridTooLarge(Problem):
    """Only an oversized sampling grid can trigger a coarser retry."""


class Plan(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    mode: Literal["cxr","lung","anatomy","both","mri"]
    confirmed: bool
    resolution: Literal[3,6] = 6
    allow_coarser: bool = False
    token: str | None = Field(default=None, pattern="^[a-f0-9]{48}$")
    series: int = Field(default=0, ge=0, lt=512)
    image: routing.Preview | None = None

    @model_validator(mode="after")
    def scope(self):
        if self.mode=="mri" and self.resolution!=3:
            raise ValueError("MRI requires the 3 mm profile")
        if self.allow_coarser and (self.mode not in {"both","anatomy"} or self.resolution!=3):
            raise ValueError("invalid alternate resolution")
        if not self.confirmed or bool(self.token)==bool(self.image):
            raise ValueError("confirm exactly one input")
        if self.image and (self.mode!="cxr" or self.series or self.image.token or self.image.series):
            raise ValueError("raster is only valid for a chest radiograph")
        return self

    def tools(self):
        return ["lung","anatomy"] if self.mode=="both" else [self.mode]


def assets(tool, resolution):
    if tool=="mri":
        return [(routing.LOCAL/"totalsegmentator"/mri.ZIP_NAME,None)]
    if tool in CHECKPOINTS:
        file, digest = CHECKPOINTS[tool]
        return [(routing.LOCAL/file,digest)]
    number, digest, plan = PROFILES[resolution]
    root = (routing.LOCAL/"totalsegmentator"/f"Dataset{number}_TotalSegmentator_total_{resolution}mm_1559subj"/
            "nnUNetTrainer_4000epochs_NoMirroring__nnUNetPlans__3d_fullres")
    return [(root/"fold_0/checkpoint_final.pth",digest), (root/"plans.json",plan),
            (root/"dataset.json",DATASET_HASH)]


@lru_cache(maxsize=16)
def fingerprint(file, size, modified):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def status(tool, resolution=6):
    if not routing.PYTHON.is_file() or not WORKER.is_file():
        return "缺少本机放射科运行环境。"
    if tool=="mri":
        return mri.status(assets(tool,3)[0][0])
    try:
        for file, digest in assets(tool,resolution):
            stat = file.stat()
            if fingerprint(file,stat.st_size,stat.st_mtime_ns)!=digest:
                return "模型文件校验失败，请核对版本。"
    except OSError:
        return "缺少权重或配置，请检查本机模型目录。"
    return ""


def resolve(plan, sessions):
    """Pin the selected stack at request start, before the ticket expires."""
    if not plan.token:
        return None
    group = sessions.get(plan.token)
    if not group or plan.series>=len(group):
        raise Problem("序列已过期或不存在，请重新导入。")
    stack = group[plan.series]
    if stack.scout:
        raise Problem("定位像不能用于此项分析，请选择正式序列。")
    if plan.mode=="cxr":
        tags = stack.routing_tags or {}
        if (stack.modality not in {"CR","DX"} or len(stack.pixels)!=1 or
                tags.get("ViewPosition","").upper() not in ("","AP","PA") or
                tags.get("BodyPartExamined","").upper() not in ("","CHEST","LUNG","THORAX")):
            raise Problem("请选用单张正位胸片（CR / DX）。")
    else:
        if plan.mode=="mri":
            if stack.modality not in ("MR","NIfTI") or len(stack.pixels)<8:
                raise Problem("MRI 分割需要至少 8 层的三维 MR 序列。")
        elif stack.modality not in ("CT","NIfTI") or len(stack.pixels)<8:
            raise Problem("此工具需要至少 8 层的三维 CT，不能使用单张截图或其他模态。")
        if ("lung" in plan.tools() and
                (stack.routing_tags or {}).get("BodyPartExamined","").upper() not in
                ("","CHEST","LUNG","THORAX","CHESTABDOMEN","CHESTABDPELVIS")):
            raise Problem("该序列的部位信息与胸部 CT 不符。")
        if stack.axes is None or not all(stack.spacing):
            raise Problem("缺少方向、间距或灰度转换信息，无法可靠重采样。请选择完整的三维序列。")
    return stack


def check_pair(current, prior):
    """Reject contradictory metadata. Missing tags still require user confirmation."""
    if current is None or prior is None:
        return
    for key, label in (("BodyPartExamined","检查部位"),("ViewPosition","投照体位")):
        a,b = ((s.routing_tags or {}).get(key,"").strip().upper() for s in (current,prior))
        if a and b and a!=b:
            raise Problem("两期 DICOM 的"+label+"标记不同，请核对后再对照。")


def radiograph(plan, stack):
    import numpy as np
    from PIL import Image

    if stack is None:
        data = plan.image
        try:
            pixels = base64.b64decode(data.rgb,validate=True)
            plane = np.asarray(Image.frombytes("RGB",(data.width,data.height),pixels).convert("L"))
            if len(pixels)!=data.width*data.height*3:
                raise ValueError
        except (ValueError, OSError):
            raise Problem("胸片预览编码无效，请重新选择图片。") from None
    else:
        plane = stack.pixels[0]
        low, high = np.percentile(plane,[.5,99.5])
        if not np.isfinite(plane).all() or low>=high:
            raise Problem("胸片像素无效或对比度不足。")
        plane = np.clip((plane-low)*255/(high-low),0,255)
        if stack.invert:
            plane = 255-plane
    if min(plane.shape)<64 or not np.ptp(plane):
        raise Problem("胸片过小或灰度恒定，请核对原图。")
    return plane.astype(np.float32)


def canonical(stack, tool, resolution):
    import numpy as np
    import nibabel as nib

    directions = stack.axes
    if not np.isfinite(directions).all() or not np.allclose(
            directions.T@directions,np.eye(3),atol=.002):
        raise Problem("影像方向与像素间距不一致。")
    if np.min(np.abs(directions).max(axis=0))<.999:
        raise Problem("暂不处理倾斜序列，请使用标准轴位重建序列。")
    pixels = stack.pixels
    if not np.isfinite(pixels).all() or not np.ptp(pixels):
        raise Problem("序列存在无效值或灰度恒定。")
    if tool!="mri" and (pixels.min()>=-100 or pixels.max()<=-300):
        raise Problem("灰度范围与预期 CT 输入不符，请确认原始 HU 和覆盖范围。")
    orient = nib.orientations.io_orientation(nib.affines.from_matvec(directions,[0,0,0]))
    ras = nib.orientations.apply_orientation(pixels.T,orient)
    inverse = nib.orientations.inv_ornt_aff(orient,pixels.T.shape)
    spacing = np.abs(inverse[:3,:3]).T @ np.array(stack.spacing)[[1,0,2]]
    target = np.array([.703125,.703125,1.25] if tool=="lung" else [resolution]*3)
    extent = (np.array(ras.shape)-1)*spacing
    shape = tuple(round(x)+1 for x in extent/target)
    maximum = 24_000_000 if tool=="lung" else 2_100_000
    if min(shape)<4:
        raise Problem("重采样后覆盖范围过小，请核对扫描范围。")
    if max(shape)>1024 or math.prod(shape)>maximum:
        raise GridTooLarge("重采样尺寸超出本机范围，请核对原始序列。")
    return ras, shape, extent/(np.asarray(shape)-1), inverse


def invoke(tool, folder, checkpoint, shape, stopped):
    env = {k: os.environ[k] for k in ("SystemRoot","PATH","TEMP","TMP","USERPROFILE",
           "LOCALAPPDATA","APPDATA","HOME") if k in os.environ}
    env.update(OMP_NUM_THREADS="4",HF_HUB_OFFLINE="1",TORCH_FORCE_WEIGHTS_ONLY_LOAD="1")
    args = [str(routing.PYTHON),"-I","-B",str(WORKER),tool,str(checkpoint),*map(str,shape)]
    with subprocess.Popen(args,cwd=folder,env=env,stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
        deadline = time.monotonic()+900
        while proc.poll() is None:
            if stopped.wait(.25):
                proc.kill()
                raise InterruptedError
            if time.monotonic()>deadline:
                proc.kill()
                raise Problem("放射科工具运行超时，请缩小影像范围。")
        if proc.returncode:
            raise Problem("本机模型运行失败，请检查影像依赖和可用内存。")
    return json.loads((folder/"result.json").read_text(encoding="utf8"))


def overlay(volume, index, mask=None, box=None):
    """An axial research preview in RAS grid order, not an original slice index."""
    import numpy as np
    from PIL import Image, ImageDraw
    gray = np.clip((volume[:,:,index].T[::-1,::-1]+1000)*.17,0,255).astype("uint8")
    frame = Image.fromarray(gray).convert("RGB")
    w,h = frame.size
    if mask is not None:
        labels = mask[:,:,index].T[::-1,::-1].astype("int32")
        colours = np.stack([(labels*k)%200+55 for k in (53,91,133)],axis=-1)
        frame.paste(Image.fromarray(colours.astype("uint8")),mask=Image.fromarray(((labels>0)*112).astype("uint8")))
    else:
        a,b,_,x,y,_ = box
        ImageDraw.Draw(frame).rectangle([w-1-x,h-1-y,w-1-a,h-1-b],outline="#ffb900",width=2)
    factor = 512/max(w,h)
    frame = frame.resize((max(1,round(w*factor)),max(1,round(h*factor))))
    stream = io.BytesIO()
    frame.save(stream,"PNG")
    return base64.b64encode(stream.getvalue()).decode("ascii")


def summarise(tool, raw, folder, grid, resolution):
    import numpy as np
    if tool=="cxr":
        scores = raw["scores"]
        if len(scores)!=18 or not all(0<=v<=1 for v in scores):
            raise ValueError
        rows = sorted(zip(XR_LABELS,scores),key=lambda x:-x[1])
        values = [f"{name} {value:.3f}" for name,value in rows]
        return dict(model="DenseNet121 · 224", items=values,values=dict(rows),
                    text="胸片标签分数前三项　"+"、".join(values[:3])+"。仅供核对，分数未经校准，不能据此判定阳性。")

    ras,shape,spacing,inverse = grid
    if tool=="lung":
        n = raw["count"]
        if not (0<=n<=300 and len(raw["scores"])==len(raw["boxes"])==min(n,10)):
            raise ValueError
        items = []
        for i,(box,score) in enumerate(zip(raw["boxes"],raw["scores"]),1):
            coords = np.asarray(box,dtype=float).reshape(2,3)
            if not np.isfinite(coords).all() or not 0<=score<=1 or (coords[0]>coords[1]).any():
                raise ValueError
            point = coords.mean(axis=0).clip(0,np.asarray(shape)-1)
            voxel = point*(np.asarray(ras.shape)-1)/(np.asarray(shape)-1)
            x,y,z = np.rint((inverse@np.r_[voxel,1])[:3]).astype(int)+1
            items.append(f"候选 {i} · 分数 {score:.3f} · 原序列第 {z} 层，第 {y} 行，第 {x} 列")
        text = f"阈值 0.02，得到 {n} 个候选框。"
        result = dict(model="MONAI RetinaNet · 3D",items=items)
        if items:
            # The drawn box is mapped to the canonical source grid.
            corners = np.asarray(raw["boxes"][0],dtype=float).reshape(2,3).clip(0,np.asarray(shape)-1)
            corners *= (np.asarray(ras.shape)-1)/(np.asarray(shape)-1)
            result["preview"] = overlay(ras, round(corners[:,2].mean()),box=corners.flatten())
            text += items[0]+"。候选需逐层人工核对。"
        else:
            text += "未返回候选不代表排除病变。"
        return dict(result,text=text)

    labels = np.load(folder/"labels.npy",allow_pickle=False)
    if tool=="mri":
        _,names = mri.entries(assets(tool,3)[0][0])
    else:
        meta = assets(tool,resolution)[2][0]
        names = json.loads(meta.read_text(encoding="utf8"))["labels"]
    if (labels.shape!=shape or labels.dtype!=np.uint8 or raw["classes"]!=len(names) or (tool!="mri" and len(names)!=len(ANATOMY))
            or labels.max()>=len(names)):
        raise ValueError
    counts = np.bincount(labels.ravel(),minlength=len(names))
    sizes = counts * spacing.prod()/1000
    present = sorted((name for name,k in names.items() if k and counts[k]),key=lambda x:-sizes[names[x]])
    values = {(name if tool=="mri" else ANATOMY[names[name]]):float(sizes[names[name]]) for name in present}
    items = [f"{label} · {size:.2f} mL" for label,size in values.items()]
    text = f"{resolution} mm 模式，掩膜中有 {len(items)} 种非背景标签。"
    if items:
        text += "按网格估算的最大区域　"+"、".join(items[:3])+"。仅限扫描范围，不代表完整器官体积。"
    else:
        text += "没有有效前景，请核对扫描范围。"
    result = dict(model=("TotalSegmentator MR" if tool=="mri" else "TotalSegmentator")+f" · {resolution} mm",
                  items=items,text=text,values=values,resolution=resolution)
    if items:
        # Sample the source plane on the same grid as the segmentation.
        axes = [np.rint(np.linspace(0,n-1,m)).astype(int) for n,m in zip(ras.shape,shape)]
        idx = int(np.count_nonzero(labels,axis=(0,1)).argmax())
        sampled = ras[np.ix_(*axes)]
        if tool=="mri":
            low,high = np.percentile(sampled,[1,99])
            sampled = (sampled-low)*1500/max(high-low,1e-8)-1000
        result["preview"] = overlay(sampled,idx,mask=labels)
        shown = set(np.unique(labels[:,:,idx]).tolist())
        result["legend"] = [[(names[name]*k)%200+55 for k in (53,91,133)] if names[name] in shown
                            else None for name in present]
    return result


def run(tool, plan, stack, stopped):
    import numpy as np
    try:
        note = status(tool,plan.resolution)
        if note:
            raise Problem(note)
        grid = canonical(stack,tool,plan.resolution) if tool!="cxr" else None
        pixels,shape = grid[:2] if grid else (radiograph(plan,stack),())
        checkpoint = assets(tool,plan.resolution)[0][0]
        with TemporaryDirectory(dir=routing.LOCAL) as tmp:
            folder = Path(tmp)
            np.save(folder/"pixels.npy",pixels,allow_pickle=False)
            raw = invoke(tool,folder,checkpoint,shape,stopped)
            result = summarise(tool,raw,folder,grid,plan.resolution)
            if tool=="cxr":
                from PIL import Image
                preview=Image.fromarray(pixels.astype(np.uint8))
                preview.thumbnail((672,672))
                stream=io.BytesIO()
                preview.save(stream,"PNG")
                result["preview"]=base64.b64encode(stream.getvalue()).decode("ascii")
            return result
    except InterruptedError:
        raise
    except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError):
        raise Problem("无法读取影像或模型输出，请检查输入和本机运行环境。") from None


def consult(plan, stack, question, stopped, emit, *, on_failure=None, checkpoint=None, schedule=None):
    """Only the radiology role can run these explicitly confirmed tools."""
    approved = plan.tools()
    if stopped.is_set():
        raise InterruptedError
    ordered = []
    if len(approved)>1:
        emit(dict(stage="安排已确认的 CT 检查",role="radiology"))
        try:
            ordered = (schedule or assistant.schedule)(question,approved,batch=True)
        except (vision.Unavailable,ValueError,TypeError,KeyError,IndexError,AttributeError):
            pass
    results = []
    for tool in ordered+[k for k in approved if k not in ordered]:
        if checkpoint:
            checkpoint()
        if stopped.is_set():
            raise InterruptedError
        via = "模型调度" if tool in ordered else ("按计划执行" if len(approved)>1 else "已确认")
        emit(dict(stage="正在执行"+assistant.TOOLS[tool],role="radiology"))
        start = time.monotonic()
        retry = ""
        try:
            try:
                record = run(tool,plan,stack,stopped)
            except GridTooLarge:
                if tool!="anatomy" or not plan.allow_coarser:
                    raise
                retry = "3 mm 网格过大，按授权改用 6 mm"
                emit(dict(stage=retry,role="radiology"))
                if checkpoint:
                    checkpoint()
                if stopped.is_set():
                    raise InterruptedError
                record = run(tool,plan.model_copy(update={"resolution":6,"allow_coarser":False}),stack,stopped)
                via = retry
        except Problem as exc:
            if on_failure is None:
                raise
            on_failure(tool,(retry+"，仍未完成。" if retry else "")+str(exc))
            continue
        if retry:
            record = dict(record,retried=True)
        results.append(dict(record,tool=tool,via=via,seconds=round(time.monotonic()-start,1)))
    return results

