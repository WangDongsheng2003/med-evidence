"""Optional local box-prompted segmentation of a single raster frame."""
import base64
from functools import lru_cache
import hashlib
from io import BytesIO
from pathlib import Path
import os
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock

from fastapi import HTTPException

from .routing import LOCAL, PYTHON

ROOT = LOCAL / "medsam2"
CHECKPOINT = "MedSAM2_latest.pt"
CONFIG = "configs/sam2.1_hiera_t512.yaml"
SHA256 = "c92743b99f00d078bf32a3afcc38aaa9faf1c1692dffe3eaa7a90938c1991060"
LIMIT = 70 * 1024**2
SLOT = Lock()


@lru_cache(maxsize=2)
def verified(path, modified, size):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == SHA256


def status():
    try:
        if not PYTHON.is_file() or not all((ROOT / item).is_file() for item in
                ("runner.py", "source/sam2/" + CONFIG, "source/sam2/build_sam.py")):
            return "本机尚未安装框选分割组件。"
        path = ROOT / CHECKPOINT
        if not path.is_file():
            return f"请将 {CHECKPOINT} 放入 local/medsam2 后重试。"
        info = path.stat()
        if not verified(path, info.st_mtime_ns, info.st_size):
            return "框选分割权重校验失败，请核对文件是否完整。"
    except OSError:
        return "无法读取本机框选分割文件。"
    return ""


def invoke(folder, coords):
    env = {k: os.environ[k] for k in ("SystemRoot", "PATH", "TEMP", "TMP", "USERPROFILE",
           "LOCALAPPDATA", "APPDATA", "HOME") if k in os.environ}
    env.update(OMP_NUM_THREADS="4", HF_HUB_OFFLINE="1", TORCH_FORCE_WEIGHTS_ONLY_LOAD="1")
    subprocess.run([str(PYTHON), "-I", "-B", str(ROOT / "runner.py"),
                    "--device", "cpu", "--precision", "float32", "--source", str(ROOT / "source"),
                    "--config", CONFIG, "--checkpoint", str(ROOT / CHECKPOINT),
                    "--image", "input.png", "--mask-output", "mask.png",
                    "--overlay-output", "overlay.png", "--prompt-output", "prompt.png",
                    "--box", *map(str, coords)], cwd=folder, env=env,
                   capture_output=True, check=True, timeout=150,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def encode(image):
    buf = BytesIO()
    image.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def segment(data, x, y, w, h):
    from PIL import Image
    if not SLOT.acquire(blocking=False):
        raise HTTPException(429, "正在处理另一张图片，请稍后重试。")
    try:
        try:
            with Image.open(BytesIO(data), formats=["PNG"]) as frame:
                width, height = frame.size
                if (width * height > 16777216 or max(frame.size) > 16384 or
                        frame.is_animated or frame.mode not in ("RGB", "RGBA", "L")):
                    raise ValueError
                if min(x, y) < 0 or min(w, h) < 8 or x+w > width or y+h > height:
                    raise HTTPException(422, "请在原图内框选至少 8 × 8 像素的目标。")
                image = frame.convert("RGB")
                image.info.clear()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            raise HTTPException(422, "请使用有效的单帧 PNG，最多 1677 万像素。") from None
        note = status()
        if note:
            raise HTTPException(503, note)
        with TemporaryDirectory(dir=ROOT) as folder:
            work = Path(folder)
            image.save(work / "input.png")
            invoke(work, (x/width, y/height, (x+w)/width, (y+h)/height))
            with Image.open(work / "mask.png") as mask, Image.open(work / "overlay.png") as overlay:
                if mask.size != image.size or overlay.size != image.size or mask.mode != "L":
                    raise ValueError
                hist = mask.histogram()
                if not hist[255] or not hist[0] or sum(hist[1:255]):
                    raise HTTPException(422, "未得到有效掩膜，请调整选区后重试。")
                overlay.thumbnail((960, 960))
                return dict(mask=encode(mask), overlay=encode(overlay), area_pixels=hist[255])
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "本机分割超时，请稍后重试。") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise HTTPException(503, "本机框选分割失败，请检查推理环境和输出。") from None
    finally:
        SLOT.release()

