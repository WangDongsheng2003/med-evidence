"""Local readers for whole slides and distinct, small TIFF tissue blocks."""
import base64
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

LIMIT = 2 * 1024**3
SIZE = 224
BLOCK_LIMIT = 12 * 1024**2


def read_block(raw):
    """Decode only the main field. Auxiliary TIFF pages may contain slide labels."""
    from PIL import Image
    if len(raw)>BLOCK_LIMIT or raw[:4] not in (b"II*\0",b"MM\0*"):
        raise ValueError("invalid block")
    with Image.open(io.BytesIO(raw), formats=["TIFF"]) as image:
        width,height = image.size
        if (image.mode!="RGB" or not SIZE<=min(width,height) or max(width,height)>2048
                or image.getexif().get(274, 1)!=1):
            raise ValueError("invalid primary field")
        x,y = (width-SIZE)//2,(height-SIZE)//2
        tile = image.crop((x,y,x+SIZE,y+SIZE))
        if all(low==high for low,high in tile.getextrema()):
            raise ValueError("uniform field")
        # Send RGB only, not metadata, file name or auxiliary pages.
        return dict(width=width,height=height,x=x,y=y,
                    rgb=base64.b64encode(tile.tobytes()).decode("ascii"))


def available():
    try:
        import openslide
        return bool(openslide.OpenSlide)
    except (ImportError,OSError):
        return False


def sample(path):
    import numpy as np
    import openslide
    from PIL import Image

    if openslide.OpenSlide.detect_format(str(path)) not in {"generic-tiff","aperio","hamamatsu"}:
        raise ValueError("unsupported slide")
    with openslide.OpenSlide(str(path)) as slide:
        w,h = slide.dimensions
        if not SIZE<=min(w,h) or max(w,h)>500000:
            raise ValueError("invalid size")
        nx,ny = min(4,w//SIZE), min(4,h//SIZE)
        # Sample within each cell separately. Prefer a non-uniform patch to white margins.
        tiles = []
        for j in range(ny):
            for i in range(nx):
                best = None
                for t,u in ((.5,.5),(.25,.75),(.75,.25),(.25,.25),(.75,.75)):
                    x = round((i+(0.5))*w/nx-SIZE/2+(t-.5)*(w/nx-SIZE))
                    y = round((j+(0.5))*h/ny-SIZE/2+(u-.5)*(h/ny-SIZE))
                    image = slide.read_region((x,y),0,(SIZE,SIZE))
                    if image.getextrema()[3][0]!=255:
                        continue
                    rgb = image.convert("RGB")
                    gray = np.asarray(rgb.convert("L"))
                    score = float(gray.std())*float(((gray>8)&(gray<245)).mean())
                    if score>1 and (best is None or score>best[0]):
                        best = score,x,y,rgb
                if not best:
                    continue
                _,x,y,rgb = best
                stream = io.BytesIO()
                rgb.resize((112,112),Image.Resampling.BILINEAR).save(stream,"PNG")
                tiles.append(dict(x=x,y=y,rgb=base64.b64encode(rgb.tobytes()).decode("ascii"),
                                  thumb=base64.b64encode(stream.getvalue()).decode("ascii")))
    if len(tiles)<2:
        raise ValueError("not enough distinct fields")
    return dict(width=w,height=h,tiles=tiles)


def mount(app,checks):
    slot = Lock()

    @app.post("/assistant/pathology-block",dependencies=checks)
    async def block(request: Request):
        if request.headers.get("content-type")!="application/octet-stream":
            raise HTTPException(415,"请使用 TIFF 图块入口。")
        if not slot.acquire(False):
            raise HTTPException(429,"病理图片正在处理，请稍后重试。")
        try:
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw)+len(chunk)>BLOCK_LIMIT:
                    raise HTTPException(413,"每个 TIFF 图块上限为 12 MiB。")
                raw.extend(chunk)
            try:
                data = await run_in_threadpool(read_block, raw)
            except ImportError:
                raise HTTPException(503,"请检查本机图像读取依赖。") from None
            except Exception:
                raise HTTPException(422,"无法读取病理图块。请使用首帧为正向 RGB、每边 224 至 2048 像素且中心非纯色的 TIFF。") from None
            return JSONResponse(data,headers={"Cache-Control":"no-store"})
        finally:
            slot.release()

    @app.post("/assistant/slide-fields",dependencies=checks)
    async def read(request: Request):
        if request.headers.get("content-type")!="application/octet-stream":
            raise HTTPException(415,"请使用病理科大图入口。")
        if not available():
            raise HTTPException(503,"需要安装 slides 依赖。")
        if not slot.acquire(False):
            raise HTTPException(429,"已有病理大图正在处理。")
        try:
            with TemporaryDirectory(prefix="case-slide-") as tmp:
                path = Path(tmp)/"input.tif"
                total = 0
                with path.open("wb") as f:
                    async for chunk in request.stream():
                        total += len(chunk)
                        if total>LIMIT:
                            raise HTTPException(413,"单文件上限为 2 GiB。")
                        await run_in_threadpool(f.write,chunk)
                with path.open("rb") as f:
                    if f.read(4) not in (b"II*\0",b"MM\0*",b"II+\0",b"MM\0+"):
                        raise HTTPException(422,"请选择有效的单文件切片。")
                try:
                    result = await run_in_threadpool(sample,path)
                except Exception:
                    raise HTTPException(422,"无法读取切片或有效视野不足两个，请检查分块格式、脱敏和取样范围。") from None
            return JSONResponse(result,headers={"Cache-Control":"no-store"})
        except OSError:
            raise HTTPException(503,"病理临时文件读写失败，请检查本机空间。") from None
        finally:
            slot.release()
