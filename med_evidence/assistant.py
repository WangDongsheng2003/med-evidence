"""Bounded, stateless function calling for the local workbench.

The browser owns files, masks and full results. The controller receives only the
approved capabilities and typed observations. It never interprets tool text as code.
"""
import json
import re
from pathlib import Path
from threading import Lock
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import qa, vision

REGISTRY = json.loads(Path(__file__).with_name("capabilities.json").read_text(encoding="utf8"))
TOOLS = {key: item["label"] for key, item in REGISTRY.items()}
ALLOWED = {}
NEEDS = {}
for key, item in REGISTRY.items():
    # A retry is unlocked by an empty search, not by a successful result.
    if "needs" in item and key != "refine":
        NEEDS[key], = item["needs"]
    if key not in ("refine", "chat") and not item.get("mdt"):
        for kind in item["kinds"]:
            ALLOWED.setdefault(kind, set()).add(key)
TITLES = {"ok": "完成", "empty": "没有命中", "failed": "失败", "skipped": "缺少前置结果"}


class Observation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: str = Field(min_length=1, max_length=20)
    state: Literal["ok", "empty", "failed", "skipped"]
    count: int | None = Field(default=None, ge=0, le=10000)
    clipped: bool = False


class Decision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    kind: Literal["none", "image", "thyroid", "report", "document", "study"]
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
        if "box" in names and "segment" in names:
            raise ValueError("choose a single segmentation method")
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
    selected, = schedule(body.question, candidates, body.observations)
    return selected


def schedule(question, candidates, observations=(), *, batch=False, descriptions=None, arguments=None):
    instruction = ("你是放射科调度器。按问题要求安排已确认的检查，按执行顺序调用全部所给函数，每项恰好一次。"
                   if batch else "你是本机工具调度器。从所给函数中只调用一个。优先处理主要任务，根据工具结果选择下一步。")
    messages = [{"role": "system", "content": (
        instruction +
        "禁止直接作答、诊断或猜测测量值。"+
        ("有参数的函数必须使用限定值，其余参数为空对象。" if arguments else "参数为空对象。"))},
        {"role": "user", "content": vision._clean(question)}]
    for i, item in enumerate(observations):
        call = _call(item.name, i)
        messages.append({"role": "assistant", "content": "", "tool_calls": [call]})
        result = {"状态": TITLES[item.state], "数量": item.count, "触边": item.clipped}
        messages.append({"role": "tool", "tool_call_id": call["id"], "name": item.name,
                         "content": json.dumps(result, ensure_ascii=False)})
    labels = descriptions if descriptions is not None else TOOLS
    specs = []
    expected = arguments or {}
    for k in candidates:
        fields = {name:{"type":"integer" if type(value) is int else "string","enum":[value]}
                  for name,value in expected.get(k,{}).items()}
        schema = {"type":"object","properties":fields,"additionalProperties":False}
        if fields:
            schema["required"] = list(fields)
        specs.append(dict(type="function",function=dict(name=k,description=labels[k],parameters=schema)))
    packet = vision._exchange("/v1/chat/completions", dict(
        model=vision.MODEL, messages=messages, tools=specs, tool_choice="required",
        stream=False, temperature=0, max_tokens=160), timeout=24)
    choice, = packet["choices"]
    calls = choice["message"]["tool_calls"]
    limit = len(candidates) if batch else 1
    if choice["finish_reason"]!="tool_calls" or not isinstance(calls,list) or not 1<=len(calls)<=limit:
        raise ValueError("invalid tool count")
    selected = []
    for call in calls:
        fn = call["function"]
        if (call["type"]!="function" or fn["name"] not in candidates or fn["name"] in selected
                or not isinstance(fn["arguments"],str) or len(fn["arguments"])>512):
            raise ValueError("invalid tool response")
        args = json.loads(fn["arguments"],object_pairs_hook=qa._unique_object)
        approved = expected.get(fn["name"],{})
        if (args!=approved or any(type(args[k]) is not type(v) for k,v in approved.items())):
            raise ValueError("invalid tool arguments")
        selected.append(fn["name"])
    return selected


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
    if len(pending) > 1:
        candidates = [k for k in candidates if k not in ("draft", "box_draft")]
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
