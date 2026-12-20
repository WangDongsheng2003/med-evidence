"""Compose an observation draft using only measured values and allowed findings."""
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import qa

Positive = Annotated[float, Field(gt=0, le=1e15, allow_inf_nan=False)]


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Measurement(Inputs):
    unit: Literal["px", "mm"]
    area: Positive
    long: Positive | None
    short: Positive | None

    @model_validator(mode="after")
    def check_axes(self):
        if (self.long is None) != (self.short is None):
            raise ValueError("径线必须成对提供")
        return self


class Features(Inputs):
    ratio: Positive
    mean: float = Field(ge=0, le=255)
    bright: int | None = Field(ge=0, le=16777216)


class DraftInput(Inputs):
    components: int = Field(ge=1, le=16777216)
    selected: bool
    touches_edge: bool
    measurement: Measurement | None
    features: Features | None

    @model_validator(mode="after")
    def require_results(self):
        if not self.measurement and not self.features:
            raise ValueError("至少需要一项有效结果")
        return self


def _choices(data):
    # All alternatives for a field describe the same tool output. No free numeric tokens.
    choices = {}
    checks = []
    if data.touches_edge:
        checks.append("请扩大选框，核对轮廓是否完整。")
    if data.components > 1:
        checks.append("请确认选中的是目标区域。")
    m = data.measurement
    if m:
        area = str(m.area).removesuffix(".0")
        if m.long is None:
            choices["measurement"] = [f"区域面积为 {area} {m.unit}²，未获得有效中心径线。"]
            checks.append("请核对区域大小和中心位置。")
        else:
            axes = f"{m.long} × {m.short} {m.unit}"
            choices["measurement"] = [
                f"中心长短径为 {axes}，面积为 {area} {m.unit}²。",
                f"区域面积为 {area} {m.unit}²，中心长短径为 {axes}。",
            ]
        if m.unit == "px":
            checks.append("如需实际尺寸，请先核实图像比例并标定。")
    f = data.features
    if f:
        spots = "区域过小，未筛查亮点。" if f.bright is None else f"亮点候选 {f.bright} 处。"
        choices["features"] = [
            f"外接框高宽比 {f.ratio}，灰度均值 {f.mean}。{spots}",
            f"区域灰度均值 {f.mean}，外接框高宽比 {f.ratio}。{spots}",
        ]
        if f.bright:
            checks.append("请在原图中逐处核对亮点位置。")
    choices["review"] = checks or ["请对照原图核对候选轮廓。"]
    return choices


def compose(data, complete):
    choices = _choices(data)
    schema = {"type": "object", "properties": {k: {"enum": v} for k, v in choices.items()},
              "required": list(choices), "additionalProperties": False}
    messages = qa._chat_messages(
        "根据工具结果撰写简短的超声影像观察记录。每项只用给定句子。"
        "复核提示优先关注截断、选区或缺少标定。只输出 JSON。",
        {"工具结果": data.model_dump(), "可选句子": choices})
    try:
        draft = json.loads(complete(messages, schema), object_pairs_hook=qa._unique_object)
    except (TypeError, ValueError, RecursionError):
        draft = None
    if (not isinstance(draft, dict) or set(draft) != set(choices)
            or any(draft[k] not in options for k, options in choices.items())):
        raise qa.GenerationError("草稿不符合工具结果")
    return {"description": "\n".join(draft[k] for k in choices if k != "review"),
            "review": draft["review"]}
