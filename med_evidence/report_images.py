"""Rebuild image review notes from the confirmed report and manual observations."""
from base64 import b64decode
from datetime import date
from hashlib import sha256
from io import BytesIO
from math import hypot
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .report_series import LABELS
from .case_review import SIDES


def extracted_lines(item):
    """Keep report lines distinct from targets that have comparable dimensions."""
    targets = {f"{item['ref']}.L{r['line']}" for r in item["rows"]}
    groups = {}
    for n in item["notes"]:
        if n["ref"] not in targets and n["label"] in ("影像所见", "超声记录", "检查与部位"):
            groups.setdefault(n["ref"], []).append(n["value"])
    lines = []
    for ref, values in groups.items():
        quote = "，".join(values)
        sides = set(SIDES.findall(quote))
        lines.append(dict(key=ref, quote=quote, line=int(ref.split(".L")[1]),
                          side=next(iter(sides)) if len(sides)==1 else ""))
    return lines


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Point(Observation):
    x: float = Field(ge=0)
    y: float = Field(ge=0)


class Ruler(Observation):
    marks: list[Point] = Field(min_length=2, max_length=2)
    mm: float = Field(gt=0, le=10000)


class Frame(Observation):
    modality: Literal["CT","MR","US","CR","DX","RF","PT","NM","MG","XA","OT","SC","DICOM","NIfTI"]
    series: int = Field(ge=1, le=512)
    number: int = Field(ge=1, le=100000)
    pitch: list[float] | None = Field(default=None, min_length=2, max_length=2)


class ImageLink(Observation):
    source: str = Field(pattern=r"^R[1-9]\d?(\.L?[1-9]\d{0,4})?$")
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    preview_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    width: int = Field(gt=0, le=16384)
    height: int = Field(gt=0, le=16384)
    day: str = Field(default="", max_length=10)
    side: Literal["","左","右","峡部"] = ""
    plane: Literal["","横切","纵切","轴位","冠状位","矢状位","其他"] = ""
    frame: Frame | None = None
    ruler: Ruler | None = None
    points: list[Point] | None = Field(default=None, min_length=2, max_length=2)
    axis: int | None = Field(default=None, ge=1, le=3)
    aligned: bool = False
    confirmed: bool = False

    def length(self, points, pitch=(1, 1)):
        if any(p.x > self.width or p.y > self.height for p in points):
            raise ValueError("测量端点超出当前画面。")
        a, b = points
        return hypot((a.x-b.x)*pitch[1], (a.y-b.y)*pitch[0])

    def calibration(self):
        if self.ruler:
            if self.frame:
                raise ValueError("序列切片只使用通过核对的平面间距。")
            pixels = self.length(self.ruler.marks)
            if pixels < 10:
                raise ValueError("标尺两端应相隔至少 10 像素。")
            pitch = [self.ruler.mm / pixels]*2
            text = f"人工标尺 {self.ruler.mm:g} mm / {pixels:.2f} px"
        elif self.frame and self.frame.pitch:
            pitch = self.frame.pitch
            text = "预览平面行距、列距"
        else:
            return None, "未标定，仅保留像素"
        if not all(0 < value <= 1000 for value in pitch):
            raise ValueError("请核对画面标定。")
        return pitch, f"{text} · {pitch[0]:.6g} × {pitch[1]:.6g} mm/px"

    def note(self, items):
        if not self.confirmed or self.width*self.height > 16777216:
            raise ValueError("请确认影像与当前检查的对应关系。")
        item = items.get(self.source.split(".")[0])
        if not item or item["role"] not in ("ultrasound","radiology"):
            raise ValueError("请选择当前超声或放射检查。")
        row = next((r for r in item["rows"] if r["key"] == self.source), None)
        excerpt = next((n for n in extracted_lines(item) if n["key"] == self.source), None)
        if not row and not excerpt and self.source != item["ref"]:
            raise ValueError("当前检查中找不到该目标。")
        day = item["date"] if item["kind"] == "检查" else ""
        if self.day:
            try:
                if date.fromisoformat(self.day).isoformat() != self.day:
                    raise ValueError
            except ValueError:
                raise ValueError("影像检查日期无效。") from None
            if day and self.day != day:
                raise ValueError("影像日期和检查日期不符，请分开核对。")
        side = ("峡部" if row["site"].startswith("峡") else row["site"][:1]) if row else ""
        if excerpt:
            side = excerpt["side"]
        if side and self.side and side != self.side:
            raise ValueError("影像侧别与报告目标不符。")
        label = "单张图"
        if self.frame:
            mod = self.frame.modality
            if mod not in ("NIfTI","DICOM","OT","SC") and (mod=="US") != (item["role"]=="ultrasound"):
                raise ValueError("序列模态与检查科室不符。")
            label = f"{mod} 序列 {self.frame.series} 第 {self.frame.number} 层"
        pitch, calibration = self.calibration()
        lines = [f"[{self.source}] {LABELS[item['role']]} · {item['kind']} {item['date'] or '日期待核'}"
                 f" · {label} · {self.width} × {self.height} px · 图像编号 {self.fingerprint[:12]}"]
        if row:
            lines.append(f"报告第 {row['line']} 行　{row['quote']}")
        elif excerpt:
            lines.append(f"第 {excerpt['line']} 行摘录（仅定位原文）　{excerpt['quote']}")
        else:
            lines.append("仅关联整份检查，未指定目标。")
        lines.append(f"影像记录　{self.day or '日期未填'} · {self.side or '侧别未填'} · {self.plane or '切面未填'} · {calibration}")
        if self.aligned != (self.axis is not None):
            raise ValueError("请核对切面、测量方向和对应读数。")
        if self.axis is not None and not (
                row and not row["warnings"] and pitch and self.points and side and self.side == side
                and day and day == self.day and self.plane not in ("","其他")
                and self.axis <= len(row["dimensions_mm"])):
            raise ValueError("缺少可比读数、标定、日期、侧别或切面，不能计算差值。")
        if self.points:
            pixels = self.length(self.points)
            if pixels < 1:
                raise ValueError("请重新选择两个测量端点。")
            length = self.length(self.points, pitch) if pitch else None
            lines.append(f"手动两点距离　{pixels:.2f} px" + (f" · {length:.2f} mm" if pitch else ""))
            if self.axis is not None:
                value = row["dimensions_mm"][self.axis-1]
                lines.append(f"人工确认同切面同方向 · 报告第 {self.axis} 个读数 {value:g} mm · 复测减报告 {length-value:+.2f} mm")
        if self.axis is None:
            lines.append("仅供对照，未计算与报告的差值。")
        return "\n".join(lines)


def notes(data, links):
    if len({link.fingerprint for link in links}) != len(links):
        raise ValueError("同一画面已关联，请先移除原关联。")
    items = {item["ref"]: item for item in data["items"]}
    return [link.note(items) for link in links]


def thumbnail(encoded, link):
    """Accept only small, re-encoded RGB previews. Do not forward file metadata."""
    from PIL import Image
    if not re.fullmatch(r"[a-zA-Z0-9+/]{1,600000}={0,2}", encoded):
        raise ValueError("预览格式错误。")
    raw = b64decode(encoded, validate=True)
    if sha256(raw).hexdigest() != link.preview_id:
        raise ValueError("预览与当前关联不符。")
    with Image.open(BytesIO(raw), formats=["JPEG"]) as im:
        factor = min(1, 672/max(link.width,link.height))
        if (im.mode != "RGB" or max(im.size)>672 or abs(im.width-link.width*factor)>1
                or abs(im.height-link.height*factor)>1):
            raise ValueError("预览尺寸不匹配。")
        im.load()
        return Image.frombytes("RGB", im.size, im.tobytes())
