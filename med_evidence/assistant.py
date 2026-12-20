"""Bounded, stateless function calling for the local workbench.

The browser owns files, masks and full results. The controller receives only the
approved capabilities and typed observations. It never interprets tool text as code.
"""
import json
import re
from threading import Lock
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import qa, vision

TOOLS = {
    "answer": "根据文献回答问题",
    "read": "读取当前短文档",
    "report": "核对当前报告字段",
    "passages": "定位原句",
    "segment": "分割当前甲状腺超声选区",
    "measure": "测量候选掩膜并提取特征",
    "search": "检索本机知识库",
    "refine": "首次没有命中，用精简关键词补查一次",
    "vision": "观察当前图像",
    "draft": "按已完成的读数和可用证据组织观察草稿",
}
ALLOWED = {
    "none": {"answer", "search"},
    "image": {"vision", "search"},
    "thyroid": {"segment", "measure", "search", "vision", "draft"},
    "document": {"read", "passages", "search"},
    "report": {"read", "report", "passages", "search"},
}
NEEDS = {"measure": "segment", "draft": "measure", "report": "read", "passages": "read"}
TITLES = {"ok": "完成", "empty": "没有命中", "failed": "失败", "skipped": "缺少前置结果"}


class Observation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: str = Field(min_length=1, max_length=20)
    state: Literal["ok", "empty", "failed", "skipped"]
    count: int | None = Field(default=None, ge=0, le=10000)
    clipped: bool = False


class Decision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    kind: Literal["none", "image", "thyroid", "report", "document"]
    question: str = Field(min_length=1, max_length=300)
    approved: list[str] = Field(min_length=1, max_length=6)
    observations: list[Observation] = Field(default_factory=list, max_length=7)

    @model_validator(mode="after")
    def validate_scope(self):
        names = set(self.approved)
        if len(names) != len(self.approved) or not names <= ALLOWED[self.kind]:
            raise ValueError("invalid scope")
        if any(NEEDS[k] not in names for k in names if k in NEEDS):
            raise ValueError("missing dependency")
        if re.search(r"sk-[a-zA-Z0-9_-]{12,}", self.question):
            raise ValueError("secret in instruction")
        seen = {}
        for item in self.observations:
            if item.name not in names or item.name in seen:
                raise ValueError("unrequested or repeated tool")
            if item.name in NEEDS and item.state != "skipped" and seen.get(NEEDS[item.name]) != "ok":
                raise ValueError("unmet dependency")
            if item.state == "empty" and item.name not in ("search", "refine"):
                raise ValueError("invalid empty result")
            seen[item.name] = item.state
            if item.name == "search" and item.state == "empty":
                names.add("refine")
        return self


def _call(name, index):
    return {"id": f"step_{index}", "type": "function",
            "function": {"name": name, "arguments": "{}"}}


def choose(body, candidates):
    messages = [{"role": "system", "content": (
        "你是本机工具调度器。从所给函数中只调用一个。优先处理主要任务，根据工具结果选择下一步。"
        "禁止直接作答、诊断或猜测测量值。参数为空对象。")},
        {"role": "user", "content": vision._clean(body.question)}]
    for i, item in enumerate(body.observations):
        call = _call(item.name, i)
        messages.append({"role": "assistant", "content": "", "tool_calls": [call]})
        result = {"状态": TITLES[item.state], "数量": item.count, "触边": item.clipped}
        messages.append({"role": "tool", "tool_call_id": call["id"], "name": item.name,
                         "content": json.dumps(result, ensure_ascii=False)})
    specs = [dict(type="function", function=dict(name=k, description=TOOLS[k],
             parameters={"type": "object", "properties": {}, "additionalProperties": False}))
             for k in candidates]
    packet = vision._exchange("/v1/chat/completions", dict(
        model=vision.MODEL, messages=messages, tools=specs, tool_choice="required",
        stream=False, temperature=0, max_tokens=160), timeout=24)
    choice, = packet["choices"]
    call, = choice["message"]["tool_calls"]
    fn = call["function"]
    if (choice["finish_reason"] != "tool_calls" or call["type"] != "function"
            or fn["name"] not in candidates or not isinstance(fn["arguments"], str)
            or json.loads(fn["arguments"], object_pairs_hook=qa._unique_object) != {}):
        raise ValueError("invalid tool response")
    return fn["name"]


def decide(body):
    seen = {o.name: o.state for o in body.observations}
    pending = [k for k in body.approved if k not in seen]
    for k in pending:
        if k in NEEDS and seen.get(NEEDS[k]) in ("failed", "skipped"):
            return dict(action="skip", name=k, reason="前置步骤未完成", via="guard")
    if seen.get("search") == "empty" and "refine" not in seen:
        return dict(action="call", name="refine", via="replan", reason="未命中，精简关键词补查一次")
    if not pending:
        return dict(action="finish")
    candidates = [k for k in pending if k not in NEEDS or seen.get(NEEDS[k]) == "ok"]
    # A draft may incorporate retrieval results only after the search has settled.
    if len(pending) > 1 and "draft" in candidates:
        candidates.remove("draft")
    if "vision" in candidates and ("segment" in pending or "measure" in pending):
        candidates.remove("vision")
    if not candidates:
        raise HTTPException(422, "任务依赖不完整。")
    try:
        selected = choose(body, candidates)
        return dict(action="call", name=selected, via="model")
    except (vision.Unavailable, KeyError, TypeError, ValueError, RecursionError, AttributeError):
        return dict(action="call", name=candidates[0], via="fallback", reason="模型未返回有效调用，按依赖顺序执行")


def mount(app):
    slot = Lock()

    @app.post("/assistant/next", summary="根据已批准的工具和本轮反馈选择下一步")
    def next_action(body: Decision, request: Request):
        if request.headers.get("X-Med-Evidence") != "local":
            raise HTTPException(403, "请通过本机工作台执行。")
        if not slot.acquire(blocking=False):
            raise HTTPException(429, "已有任务在规划，请稍后再试。")
        try:
            return JSONResponse(decide(body), headers=vision.HEADERS)
        finally:
            slot.release()
