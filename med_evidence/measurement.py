"""Measure one binary mask locally, then optionally look up the applicable rule."""
import hashlib
import math
import struct
import zlib
from decimal import Decimal
from pathlib import Path

from . import agent, qa
from .index import search_index

MAX_MASK_BYTES = 16 * 1024 * 1024


def _read_mask(path):
    import pymupdf

    limit = MAX_MASK_BYTES
    if isinstance(path, bytes):
        data = path
    else:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    if len(data) > limit or not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
        raise ValueError("请提供不超过 16 MiB 的 PNG 掩膜")
    if len(data) < 33 or data[24:26] != b"\x08\x00":
        raise ValueError("仅支持 8 位单通道灰度 PNG")
    width, height = struct.unpack_from(">II", data, 16)
    if not (0 < width <= 16384 and 0 < height <= 16384 and width * height <= limit):
        raise ValueError("掩膜尺寸超出限制")

    # Reject damaged files before the decoder tries to repair them.
    offset = 8
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + length
        if (end + 4 > len(data)
                or zlib.crc32(data[offset + 4:end]) != struct.unpack_from(">I", data, end)[0]):
            raise ValueError("PNG 数据损坏")
        if kind in (b"acTL", b"tRNS") or (kind == b"IHDR" and offset != 8):
            raise ValueError("请提供单帧、不含透明度的灰度掩膜")
        offset = end + 4
        if kind == b"IEND" and not length and offset == len(data):
            break
    else:
        raise ValueError("PNG 数据不完整")

    try:
        mask = pymupdf.Pixmap(data)
    except (RuntimeError, ValueError) as exc:
        raise ValueError("无法解码 PNG 掩膜") from exc
    if (mask.height, mask.width, mask.n) != (height, width, 1):
        raise ValueError("解码后的掩膜尺寸或通道数不一致")
    pixels = mask.samples
    count = pixels.count(255)
    if count + pixels.count(0) != height * width:
        raise ValueError("掩膜只能包含 0（背景）和 255（前景）")
    return [height, width], count, hashlib.sha256(data).hexdigest()


def measure(path: Path | bytes, shape, spacing=None):
    """Both pairs are in row, column order. Never infer spacing from PNG resolution."""
    if (not isinstance(shape, (tuple, list)) or len(shape) != 2
            or any(type(v) is not int or v <= 0 for v in shape)):
        raise ValueError("源图像的高和宽必须是正整数")
    actual, count, digest = _read_mask(path)
    valid = (isinstance(spacing, (tuple, list)) and len(spacing) == 2
             and all(type(v) in (int, float) and 0 < v < math.inf for v in spacing))
    area = None
    if actual != list(shape):
        rule, reason = "size_mismatch", "掩膜与源图像尺寸不一致，请核对高和宽"
    elif spacing is None:
        rule, reason = "missing_spacing", "缺少像素间距"
    elif not valid:
        rule, reason = "invalid_spacing", "行列间距必须是有限正数"
    else:
        row, col = (Decimal(str(v)) for v in spacing)
        area = float(count * row * col)
        if not math.isfinite(area) or (count and not area):
            raise ValueError("换算面积超出可表示范围")
        rule, reason = "area", None
    summary = f"前景 {count} 像素，" + (f"{reason}，未换算面积。" if reason else f"面积 {area} mm²。")
    return dict(mask_sha256=digest, mask_shape=actual, image_shape=list(shape), foreground_pixels=count,
                spacing_mm=list(spacing) if valid else None, area_mm2=area,
                rule=rule, summary=summary)


_RULES = {
    "area": ("如何用前景像素数、行间距和列间距换算面积？", "面积等于前景像素数乘以行间距和列间距。"),
    "missing_spacing": ("像素间距缺失或无效时，是否输出平方毫米面积？", "像素间距缺失或无效时，不输出平方毫米面积。"),
    "size_mismatch": ("掩膜尺寸与渲染元数据不一致时，是否暂停面积换算？", "掩膜尺寸与渲染元数据不一致时，暂停面积换算。"),
}


def explain(db: Path, facts, complete, *, search=search_index, k=3, context_chars=1600,
            retries=0, allow_pages=None):
    """One fixed measurement step precedes the agent's bounded document lookup."""
    key = facts["rule"]
    question, rule = _RULES["missing_spacing" if key == "invalid_spacing" else key]
    if not db.is_file():
        return dict(measurement=facts, question=question, **qa._abstain("missing_index"),
                    trace=[dict(tool="measure", rule=key)], steps=1, evidence_chars=0)
    result = agent.run(db, question, complete, search=search, k=k, context_chars=context_chars,
                       retries=retries, allow_pages=allow_pages)
    if result.get("reason") == "missing_focus":
        result.update(qa._abstain("rule_not_found"))
    if result["status"] == "answered":
        # Check the whole rule, not just shared tokens such as "面积".
        matches = []
        for citation in result["citations"]:
            text = "".join(citation["text"].split())
            if text.startswith(rule) or "。" + rule in text:
                matches.append(citation)
        result["trace"][-1]["accepted"] = [c["id"] for c in matches]
        if matches:
            # Do not present example numbers from a manual as this mask's values.
            refs = " ".join(f"[{c['id']}]" for c in matches)
            result.update(answer=f"{refs} {rule}", citations=matches)
        else:
            result.update(qa._abstain("rule_not_found"))
    result["trace"].insert(0, dict(tool="measure", rule=key))
    result["steps"] += 1
    return dict(measurement=facts, question=question, **result)
