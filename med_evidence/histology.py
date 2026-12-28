"""Consent-bound retrieval in a local H&E image or a confirmed set of tissue fields."""
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
import math
import os
from pathlib import Path
import subprocess
import time
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import radiology, routing

WORKER = Path(__file__).with_name("histology_worker.py").resolve()
CHECKPOINT = routing.LOCAL/"phikon-v2"/"model.safetensors"
DIGEST = "261ae680fa699b3b951597fd57aa19c02ef735805acb104b93af69b36d928569"
SIZE = 224
ENCODED = SIZE*SIZE*4


class Problem(Exception):
    pass


def status():
    if not WORKER.is_file() or not routing.PYTHON.is_file():
        return "缺少本机病理推理环境。"
    try:
        stat = CHECKPOINT.stat()
        if radiology.fingerprint(CHECKPOINT,stat.st_size,stat.st_mtime_ns)!=DIGEST:
            return "Phikon-v2 校验未通过，请检查文件是否完整。"
    except OSError:
        return "请将 model.safetensors 放入 local/phikon-v2。"
    return ""


class Plan(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    confirmed_he: bool
    width: int = Field(ge=SIZE,le=500000)
    height: int = Field(ge=SIZE,le=500000)
    origins: list[list[int]] | None = Field(default=None,min_length=2,max_length=16)
    separate_blocks: bool = False
    anchor: int = Field(ge=0,lt=16)
    tiles: list[Annotated[str,Field(min_length=ENCODED,max_length=ENCODED)]] = Field(min_length=2,max_length=16)

    @model_validator(mode="after")
    def check(self):
        if not self.confirmed_he or (not self.origins and
                (self.width*self.height>16777216 or max(self.width,self.height)>16384)):
            raise ValueError("confirm H&E and dimensions")
        if self.separate_blocks and (self.origins or max(self.width,self.height)>2048
                                     or len(set(self.tiles))!=len(self.tiles)):
            raise ValueError("distinct block fields required")
        if self.origins and (any(len(p)!=2 or not 0<=p[0]<=self.width-SIZE or
                              not 0<=p[1]<=self.height-SIZE for p in self.origins) or
                             len(set(map(tuple,self.origins)))!=len(self.origins)):
            raise ValueError("invalid slide coordinates")
        if self.anchor>=len(self.tiles) or len(self.tiles)!=len(self.positions()):
            raise ValueError("invalid sample grid")
        return self

    def positions(self):
        if self.separate_blocks:
            return [((self.width-SIZE)//2,(self.height-SIZE)//2)]*len(self.tiles)
        if self.origins:
            return self.origins
        def offsets(length):
            n = min(4,length//SIZE)
            return [((2*i+1)*length//(2*n))-SIZE//2 for i in range(n)]
        return [(x,y) for y in offsets(self.height) for x in offsets(self.width)]


def invoke(raw, anchor, stopped):
    env = {key:os.environ[key] for key in ("SystemRoot","PATH","TEMP","TMP","USERPROFILE",
           "LOCALAPPDATA","APPDATA","HOME") if key in os.environ}
    env.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",
               OMP_NUM_THREADS="4",TORCH_FORCE_WEIGHTS_ONLY_LOAD="1")
    command = [str(routing.PYTHON),"-I","-B",str(WORKER),str(anchor)]
    with subprocess.Popen(command,cwd=routing.LOCAL.parent,env=env,stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(proc.communicate,raw)
            deadline = time.monotonic()+240
            while not pending.done():
                if stopped.wait(.2):
                    proc.kill()
                    raise InterruptedError
                if time.monotonic()>deadline:
                    proc.kill()
                    raise Problem("病理特征提取超时，未生成检索结果。")
            output,_ = pending.result()
    if proc.returncode or len(output)>2048:
        raise Problem("Phikon-v2 运行失败，请检查本机推理依赖。")
    return json.loads(output)


def consult(plan, stopped, emit):
    if stopped.is_set():
        raise InterruptedError
    emit(dict(stage="提取 H&E 视野特征并检索相似区域",role="pathology"))
    start = time.monotonic()
    problem = status()
    if problem:
        raise Problem(problem)
    try:
        from PIL import Image
        frames, keep = [], []
        for index,entry in enumerate(plan.tiles):
            raw = base64.b64decode(entry,validate=True)
            if len(raw)!=SIZE*SIZE*3:
                raise ValueError
            image = Image.frombytes("RGB",(SIZE,SIZE),raw)
            if all(lo==hi for lo,hi in image.getextrema()):
                continue
            keep.append(index)
            frames.append(raw)
        if plan.anchor not in keep or len(keep)<2:
            raise Problem("参考视野为纯色或没有可对照的视野，请重新选择图片或参考位置。")
        anchor = keep.index(plan.anchor)
        if stopped.is_set():
            raise InterruptedError
        scores = invoke(b"".join(frames),anchor,stopped)
        if stopped.is_set():
            raise InterruptedError
        if (not isinstance(scores,list) or len(scores)!=len(frames)
                or not all(type(s) in (int,float) and math.isfinite(s) and -1<=s<=1 for s in scores)
                or scores[anchor]<.999):
            raise ValueError
        ranking = sorted((i for i in range(len(scores)) if i!=anchor), key=lambda i:-scores[i])
        items, images, numbers = [], [], []
        positions = plan.positions()
        for i in [anchor,*ranking[:3]]:
            x,y = positions[keep[i]]
            numbers.append(keep[i]+1)
            label = "参考" if i==anchor else f"相似度 {scores[i]:.4f}"
            if i!=anchor and frames[i]==frames[anchor]:
                label += "（与参考像素相同）"
            origin = f"图块 {keep[i]+1} 内" if plan.separate_blocks else ""
            items.append(f"{label} · {origin}左上角 ({x}, {y})")
            stream = io.BytesIO()
            Image.frombytes("RGB",(SIZE,SIZE),frames[i]).save(stream,"PNG")
            images.append(base64.b64encode(stream.getvalue()).decode("ascii"))
        source = f"H&E 大图 {plan.width} × {plan.height} px 分区抽样，未遍历整片。" if plan.origins else "H&E 局部图"
        if plan.separate_blocks:
            source = f"H&E 独立图块（每块 {plan.width} × {plan.height} px），各取首帧中心区域，未遍历整块。"
        text = (source+f"抽取 {len(plan.tiles)} 个视野，排除 {len(plan.tiles)-len(keep)} 个纯色视野。"
                f"每个视野 224 × 224 px，坐标从原图左上角 (0, 0) 起。"+
                "；".join(f"视野 {n} · {item}" for n,item in zip(numbers,items))+
                "。余弦相似度仅用于图像对照，不能据此判断疾病或组织分型。")
        return dict(tool="histology",model="Phikon-v2",via="已确认",text=text,items=items,images=images,numbers=numbers,
                    seconds=round(time.monotonic()-start,1))
    except InterruptedError:
        raise
    except (OSError,ImportError,ValueError,TypeError,OverflowError) as exc:
        raise Problem("病理视野数据或模型输出异常，未生成检索结果。") from exc
