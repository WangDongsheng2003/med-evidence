"""Explicit local OCR for short scans. Never feed unchecked output into a case."""
from base64 import b64decode, b64encode
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess

from .report_tools import MAX_TEXT

HELP = "本机未启用 Windows 简体中文文字识别。请安装中文 OCR 语言功能，或手动录入核实后的文字。"


def recognize(images):
    if os.name!="nt":
        raise ValueError(HELP)
    exe = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    command = [str(exe),"-NoProfile","-NonInteractive","-Command",
               Path(__file__).with_name("recognize.ps1").read_text(encoding="ascii")]
    payload = b"".join(b64encode(image)+b"\n" for image in images)
    try:
        process = subprocess.run(command,input=payload,capture_output=True,timeout=20+8*len(images),
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        if process.returncode==3:
            raise ValueError(HELP)
        lines = process.stdout.splitlines()
        if process.returncode or len(lines)!=len(images):
            raise OSError
        return [b64decode(line,validate=True).decode("utf-8") for line in lines]
    except (OSError,subprocess.TimeoutExpired,UnicodeError):
        raise ValueError("本机文字识别未完成，请检查语言功能，或分成单页重试。") from None


def scan(raw):
    import pymupdf
    from PIL import Image, ImageOps
    pages = []
    try:
        if raw.startswith(b"%PDF-"):
            with pymupdf.open(stream=raw,filetype="pdf") as doc:
                if doc.needs_pass or not 1<=len(doc)<=12:
                    raise ValueError("请提供未加密的 1 至 12 页 PDF。")
                for page in doc:
                    edge = max(page.rect.width,page.rect.height)
                    if edge<=0:
                        raise ValueError("无效页面尺寸。")
                    zoom = min(3,2200/edge)
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom,zoom),colorspace=pymupdf.csGRAY,alpha=False)
                    pages.append(pix.tobytes("png"))
        else:
            with Image.open(BytesIO(raw),formats=("PNG","JPEG","TIFF")) as image:
                if image.width*image.height>16_777_216 or getattr(image,"n_frames",1)!=1:
                    raise ValueError("请使用不超过 1600 万像素的单页报告图片。")
                frame = ImageOps.exif_transpose(image)
                frame.thumbnail((2200,2200))
                out = BytesIO()
                frame.convert("L").save(out,format="PNG")
                pages.append(out.getvalue())
    except (RuntimeError, OSError, Image.DecompressionBombError,ZeroDivisionError):
        raise ValueError("无法读取扫描件，请检查 PDF、PNG、JPG 或单页 TIFF。") from None
    if sum(map(len,pages))>32*1024*1024:
        raise ValueError("渲染结果过大，请拆分 PDF。")
    texts = recognize(pages)
    # Remove spacing introduced between CJK glyphs only. Never rewrite digits or IDs.
    texts = [re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])","",s.strip()) for s in texts]
    blank = [i for i,s in enumerate(texts,1) if not s]
    if blank:
        raise ValueError("以下页面未读出文字，请核查原件后重试。第 "+"、".join(map(str,blank))+" 页。")
    text = "\n\n".join(texts)
    if len(text)>MAX_TEXT:
        raise ValueError("识别结果超过 24000 字，请分段导入。")
    return dict(text=text,pages=len(pages),engine="Windows OCR")
