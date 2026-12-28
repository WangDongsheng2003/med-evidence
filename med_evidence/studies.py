"""Local, short-lived preview sessions. Tokens never enter URLs or task history."""
import asyncio
import base64
from importlib.util import find_spec
import secrets
from threading import Lock
from typing import Literal

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import assistant, box_segment, histology, radiology, routing, vision, slide_reader

MAX_BYTES = 128 * 1024**2
MAX_FILES = 512
TIMEOUT = 600


class Ticket(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    token: str = Field(pattern="^[0-9a-f]{48}$")


class Render(Ticket):
    series: int = Field(ge=0, lt=MAX_FILES)
    tool: Literal["slice","montage"]
    index: int = Field(ge=0, lt=8192)
    center: float = Field(allow_inf_nan=False)
    width: float = Field(gt=0, allow_inf_nan=False)


def local_only(request: Request):
    if request.headers.get("x-med-evidence") != "local":
        raise HTTPException(403, "请使用本机工作台。")


def parse(blobs, nifti):
    try:
        from . import volumes
    except ImportError:
        raise HTTPException(503, "缺少医学影像依赖，请安装项目的 api 依赖。") from None
    try:
        stacks = volumes.parse(blobs, nifti)
        return stacks, [item.info() for item in stacks]
    except volumes.InvalidStudy as exc:
        raise HTTPException(422, str(exc)) from None
    except Exception:
        raise HTTPException(422, "影像解析失败，请检查格式、传输语法和文件完整性。") from None


def render(stack, body):
    if body.tool not in assistant.ALLOWED["study"] or body.index >= len(stack.pixels):
        raise HTTPException(422, "切片或工具不在可用范围。")
    last = len(stack.pixels)-1
    indices = [body.index] if body.tool=="slice" else sorted({round(last*i/8) for i in range(9)})
    side = 1024 if body.tool=="slice" else 320
    return [{"index":i,"png":base64.b64encode(stack.render(i,body.center,body.width,side)).decode("ascii")}
            for i in indices]


def mount(app, db, llm, mask_ready):
    checks = [Depends(local_only)]
    slide_reader.mount(app,checks)
    sessions = {}
    lock = Lock()

    @app.get("/assistant/tools", dependencies=checks)
    def tools():
        try:
            vision.check()
            visual = True
        except (vision.Unavailable,ValueError,TypeError,AttributeError):
            visual = False
        try:
            from . import volumes
            volume_ready = bool(volumes.Stack)
        except (ImportError,OSError):
            volume_ready = False
        status = dict(dialogue=visual, generator=llm.is_file() and find_spec("llama_cpp") is not None,
                      index=db.is_file(), mask=mask_ready(), volume=volume_ready)
        router_note = routing.status()
        status["router"] = not router_note
        box_note = box_segment.status()
        status["box"] = not box_note
        rows = []
        ready = {}
        def available(key):
            spec = assistant.REGISTRY[key]
            if key not in ready:
                own = "backend" not in spec or status.get(spec["backend"], False)
                ready[key] = own and all(available(name) for name in spec.get("needs",[]))
            return ready[key]
        for key, spec in assistant.REGISTRY.items():
            rows.append(dict(id=key,ready=available(key),**spec))
            if key=="histology":
                note = histology.status()
                rows[-1].update(ready=not note,note=note)
            elif key=="slide_fields":
                rows[-1].update(ready=slide_reader.available())
            elif key in ("lab_review","case_qc","compare_study","multi_measure"):
                rows[-1].update(ready=key!="multi_measure" or status["mask"])
            elif spec.get("mdt"):
                note = radiology.status(key)
                rows[-1].update(ready=volume_ready and not note, note=note)
            if key == "route" and router_note:
                rows[-1]["note"] = router_note
            if key == "box" and box_note:
                rows[-1]["note"] = box_note
        return JSONResponse({"tools":rows},headers=vision.HEADERS)

    @app.post("/assistant/box", dependencies=checks)
    async def segment_box(request: Request, x: int, y: int, w: int, h: int):
        if request.headers.get("content-type") != "image/png":
            raise HTTPException(415, "请使用 PNG。")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > box_segment.LIMIT:
                raise HTTPException(413, "图片过大。")
            data.extend(chunk)
        result = await run_in_threadpool(box_segment.segment, data, x, y, w, h)
        return JSONResponse(result, headers=vision.HEADERS)

    @app.post("/assistant/route", dependencies=checks)
    async def route(body: routing.Preview):
        tags = {}
        if body.token:
            stacks = sessions.get(body.token)
            if not stacks or body.series >= len(stacks):
                raise HTTPException(410,"影像序列已过期，请重新导入。")
            tags = stacks[body.series].routing_tags or {}
        result = await run_in_threadpool(routing.classify, body, tags)
        return JSONResponse(result,headers=vision.HEADERS)

    @app.post("/assistant/studies", dependencies=checks)
    async def upload(request: Request, nifti: bool = False):
        # Length-prefixed records, without filenames or multipart temporary files.
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415,"请使用影像导入入口。")
        if not lock.acquire(blocking=False):
            raise HTTPException(429,"正在解析另一组影像，稍后重试。")
        try:
            buf = bytearray()
            async for chunk in request.stream():
                if len(buf)+len(chunk)>MAX_BYTES+4*MAX_FILES:
                    raise HTTPException(413,"影像总大小上限为 128 MiB。")
                buf.extend(chunk)
            blobs = []
            start = 0
            while start<len(buf):
                size = int.from_bytes(buf[start:start+4],"little")
                start += 4
                if not size or start+size>len(buf) or len(blobs)>=MAX_FILES:
                    raise HTTPException(422,"影像数量超限或文件不完整。")
                blobs.append(bytes(buf[start:start+size]))
                start += size
            if not blobs:
                raise HTTPException(422,"请选择影像文件。")
            del buf
            stacks, info = await run_in_threadpool(parse, blobs, nifti)
            token = secrets.token_hex(24)
            if len(sessions)>=2:
                sessions.pop(next(iter(sessions)))
            sessions[token] = stacks
            asyncio.get_running_loop().call_later(TIMEOUT,sessions.pop,token,None)
            return JSONResponse(dict(token=token,series=info),headers=vision.HEADERS)
        finally:
            lock.release()

    @app.post("/assistant/studies/render", dependencies=checks)
    async def preview(body: Render):
        stacks = sessions.get(body.token)
        if not stacks:
            raise HTTPException(410,"影像预览已过期，请重新添加资料。")
        if body.series >= len(stacks):
            raise HTTPException(422,"序列不存在。")
        images = await run_in_threadpool(render,stacks[body.series],body)
        return JSONResponse({"images":images},headers=vision.HEADERS)

    @app.post("/assistant/studies/close", dependencies=checks)
    async def close(body: Ticket):
        sessions.pop(body.token,None)
        return {"closed":True}

    return sessions

