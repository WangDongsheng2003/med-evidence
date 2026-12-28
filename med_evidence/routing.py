"""Local modality routing. Only normalized fields and validated labels reach the UI."""
import base64
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

LOCAL = Path("local").resolve()
MODEL = LOCAL / "biomedclip"
WORKER = LOCAL / "router-runtime" / "worker.py"
PYTHON = LOCAL / "router-env" / ("Scripts/python.exe" if os.name=="nt" else "bin/python")
WEIGHTS = "open_clip_pytorch_model.bin"
SHA256 = "52cc993c5c5ff962bd0c60931874bc001e7e9b41666a385530f4a036294576be"
FILES = (WEIGHTS, "open_clip_config.json", "tokenizer.json", "tokenizer_config.json",
         "special_tokens_map.json", "vocab.txt", "biomedbert_config/config.json")
SLOT = Lock()
LABELS = {
    "modality": dict(xray="X 光", ct="CT", mri="MRI", ultrasound="超声", mammography="乳腺 X 光",
                     pet="PET", nuclear_medicine="核医学", pathology_he="HE 病理切片",
                     pathology_ihc="免疫组化切片", microscopy="显微图", fundus="眼底",
                     endoscopy="内镜", dermoscopy="皮肤镜", clinical_photo="临床照片",
                     medical_chart="图表或波形", document="文档或其他图片"),
    "body_region": dict(head_brain="头颅", eye_retina="眼部", neck="颈部", chest_lung="胸部",
                        heart="心脏", breast="乳腺", abdomen="腹部", pelvis="盆腔", spine="脊柱",
                        upper_extremity="上肢", lower_extremity="下肢", skin="皮肤",
                        gastrointestinal="消化道", whole_body="全身"),
    "view": dict(axial="横断面",coronal="冠状面",sagittal="矢状面",frontal="正位",
                 lateral="侧位",oblique="斜位",microscopic="显微视野",fundus="眼底视野",
                 endoscopic="内镜视野",photographic="摄影"),
}
DICOM = dict(CT="ct", MR="mri", US="ultrasound", CR="xray", DX="xray", RF="xray",
             XA="xray", MG="mammography", PT="pet", NM="nuclear_medicine")


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    width: int = Field(ge=1, le=672)
    height: int = Field(ge=1, le=672)
    rgb: str = Field(min_length=4, max_length=672*672*4)
    token: str | None = Field(default=None, pattern="^[0-9a-f]{48}$")
    series: int = Field(default=0, ge=0, lt=512)


@lru_cache(maxsize=2)
def verified(path, modified, size):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()==SHA256


def status():
    if not WORKER.is_file():
        return "仅 DICOM 元数据"
    try:
        if any(not (MODEL/name).is_file() or not (MODEL/name).stat().st_size for name in FILES):
            return "待补齐模型文件"
        path = MODEL / WEIGHTS
        stat = path.stat()
        if not verified(path,stat.st_mtime_ns,stat.st_size):
            return "权重校验未通过"
        if not PYTHON.is_file():
            return "缺少推理环境"
    except OSError:
        return "模型不可读"
    return ""


def invoke(tags, image):
    env = {name:os.environ[name] for name in ("SystemRoot","PATH","TEMP","TMP","USERPROFILE",
           "LOCALAPPDATA","APPDATA","HOME") if name in os.environ}
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
               TORCH_FORCE_WEIGHTS_ONLY_LOAD="1")
    result = subprocess.run([str(PYTHON if image else sys.executable), "-I", "-B", str(WORKER)],
        input=json.dumps(dict(tags=tags,image=image)).encode(), capture_output=True,
        env=env, timeout=120 if image else 8, check=True,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    return json.loads(result.stdout)


def classify(body, tags):
    try:
        if len(base64.b64decode(body.rgb,validate=True)) != body.width*body.height*3:
            raise ValueError
    except ValueError:
        raise HTTPException(422,"影像预览数据无效。") from None
    known = DICOM.get(tags.get("Modality"))
    note = status()
    if not SLOT.acquire(blocking=False):
        raise HTTPException(429,"正在识别另一张影像，请稍后重试。")
    try:
        axes = {}
        if WORKER.is_file():
            image = None if note else body.model_dump(include={"width","height","rgb"})
            try:
                axes = invoke(tags,image)["route"]
            except (OSError,subprocess.SubprocessError,ValueError,KeyError,TypeError):
                note = "本机识别失败，请检查模型文件和依赖"
                if image:
                    try:
                        axes = invoke(tags,None)["route"]
                    except (OSError,subprocess.SubprocessError,ValueError,KeyError,TypeError):
                        axes = {}
        if known:
            axes["modality"] = dict(label=known,source="metadata")
        output = {}
        for name, options in LABELS.items():
            raw = axes.get(name,{})
            label = raw.get("label")
            source = raw.get("source")
            if label not in options or source not in ("metadata","biomedclip_zero_shot","modality_consistency_rule"):
                continue
            item = dict(code=label,label=options[label],source=source)
            if source=="biomedclip_zero_shot":
                score = raw.get("confidence")
                if type(score) not in (int,float) or not math.isfinite(score) or not 0<=score<=1:
                    continue
                item["score"] = score
            output[name] = item
        return dict(axes=output, note=note if len(output)<3 else "")
    finally:
        SLOT.release()

