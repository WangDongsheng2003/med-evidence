"""Optional CPU inference on a single grayscale thumbnail, with no image storage."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import re
from threading import Lock

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

SIZE = 224
NO_STORE = {"Cache-Control": "no-store"}


class Unavailable(Exception):
    pass


class Segmenter:
    def __init__(self, directory: Path):
        self.directory = directory
        self.identity = None
        self.session = None

    def load(self):
        files = list(self.directory.glob("*.onnx"))
        if not files:
            raise Unavailable("未找到模型。请将一个 .onnx 文件放入 local/segmentation，再点击重新检查。")
        if len(files) != 1:
            raise Unavailable("请在 local/segmentation 只保留一个分割模型。")
        path = files[0]
        try:
            digest = (self.directory / "model.sha256").read_text(encoding="ascii").strip().lower()
            if not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError
        except (OSError, ValueError):
            raise Unavailable("缺少有效的 model.sha256 校验文件。") from None
        stat = path.stat()
        if not 0 < stat.st_size <= 512 * 1024**2:
            raise Unavailable("分割模型为空或超过 512 MiB。")
        identity = (path, stat.st_mtime_ns, stat.st_size, digest)
        if self.identity == identity:
            return self.session
        self.session = self.identity = None
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise Unavailable("分割模型校验失败。请确认下载完整且版本正确。")
        try:
            import onnxruntime as ort
        except (ImportError, OSError):
            raise Unavailable("未安装可用的本机推理运行库，请安装 vector 可选依赖。") from None
        try:
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            session = ort.InferenceSession(raw, options, providers=["CPUExecutionProvider"])
            source, = session.get_inputs()
            target, = session.get_outputs()
            if (source.type != "tensor(float)" or target.type != "tensor(float)" or
                    len(source.shape) != 4 or any(isinstance(n, int) and n != expected
                    for n, expected in zip(source.shape, (1, 1, SIZE, SIZE)))):
                raise ValueError
        except Exception:
            raise Unavailable("无法加载模型，请检查运行库和单通道模型输入输出。") from None
        self.identity, self.session = identity, session
        return session

    def predict(self, pixels, width, height, probabilities=False):
        model = self.load()
        import numpy as np

        values = np.frombuffer(pixels, dtype=np.uint8).astype(np.float32) / 255
        try:
            output, = model.run(None, {model.get_inputs()[0].name: values.reshape(1, 1, SIZE, SIZE)})
        except Exception:
            raise Unavailable("本机分割推理失败，请检查模型版本和输入尺寸。") from None
        if (output.shape not in ((1, SIZE, SIZE), (1, 1, SIZE, SIZE))
                or not np.isfinite(output).all() or output.min() < 0 or output.max() > 1):
            raise Unavailable("模型返回的概率图无效，未生成掩膜。")
        binary = output.reshape(SIZE, SIZE) >= 0.5
        if binary.all():
            raise Unavailable("模型将整张图标为前景，请核对输入，未生成掩膜。")
        if probabilities:
            # The editor reverses its own padding and ROI transform locally.
            return output.astype("<f4", copy=False).tobytes()
        # Restore labels with nearest-neighbour sampling at pixel centres.
        x = ((np.arange(width) + 0.5) * SIZE / width).astype(int)
        y = ((np.arange(height) + 0.5) * SIZE / height).astype(int)
        mask = binary[np.ix_(y, x)].astype(np.uint8)
        mask *= 255
        import pymupdf
        return pymupdf.Pixmap(pymupdf.csGRAY, width, height, mask.tobytes(), False).tobytes("png")


def mount(app, directory):
    service = Segmenter(directory)
    lock = Lock()

    @contextmanager
    def slot(timeout=0):
        if not lock.acquire(timeout=timeout):
            raise HTTPException(429, "分割模型正忙，请稍后重试。")
        try:
            yield
        except OSError:
            raise HTTPException(503, "无法读取本机分割文件。") from None
        finally:
            lock.release()

    @app.get("/segment", summary="核对本机分割模型")
    def status():
        try:
            # The workbench may still be loading weights in its background
            # capability probe. Wait here, never enqueue duplicate inference.
            with slot(timeout=8):
                service.load()
        except Unavailable as exc:
            return JSONResponse(dict(ready=False, message=str(exc)), headers=NO_STORE)
        return JSONResponse(dict(ready=True, size=SIZE), headers=NO_STORE)

    @app.post("/segment", summary="返回二值 PNG，或供交互编辑的单通道浮点概率图")
    async def segment(request: Request, width: int, height: int, probabilities: bool = False):
        if request.headers.get("X-Med-Evidence") != "local":
            raise HTTPException(403, "请使用本机工作台。")
        if (not 0 < width <= 16384 or not 0 < height <= 16384 or width * height > 16777216
                or request.headers.get("content-type") != "application/octet-stream"):
            raise HTTPException(422, "图像尺寸或输入格式不符合要求。")
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > SIZE * SIZE:
                raise HTTPException(413, "缩略图数据过大。")
            data.extend(part)
        if len(data) != SIZE * SIZE:
            raise HTTPException(422, "灰度缩略图不完整。")
        try:
            with slot():
                result = await run_in_threadpool(service.predict, data, width, height, probabilities)
        except Unavailable as exc:
            raise HTTPException(503, str(exc)) from None
        media = "application/octet-stream" if probabilities else "image/png"
        return Response(result, media_type=media, headers=NO_STORE)

    def ready():
        try:
            with slot():
                service.load()
            return True
        except (Unavailable, HTTPException):
            return False

    return ready
