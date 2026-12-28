"""Bounded, version-local follow-up context. Never use dialogue as case evidence."""
from collections import Counter
import re

from . import case_metrics

RECENT = 5
MAX_QUESTION = 96
MAX_REFS = 6
RECALL = re.compile(r"(?:刚才|上次|之前|上回|前面|以前|上轮|最近).{0,8}(?:问过|问了|聊了|讨论|查了|核对了|问的)|追问记录|回顾追问")
ORIGINAL = re.compile(r"原文|依据|出处|来源|证据")
TOPICS = {
    "size":r"尺寸|大小|像素|测量|径线",
    "labs":r"检验|化验|TSH|CRP",
    "dates":r"时间|日期|取材|间隔",
    "review":r"冲突|分歧|质控",
    "fusion":r"关联|归属|交叉核验",
    "needed":r"缺少|补充|补证",
}


def remember(memory, question, response):
    """Summarise older turns by topic. Keep at most one anchor per older topic."""
    if response["focus"] in {"recall","clarify"}:
        return memory
    recent = list(memory.get("recent",[]))
    older = dict(memory.get("older",{}))
    title = " ".join(question.split())
    recent.append(dict(focus=response["focus"], label=response["label"],
                       question=title[:MAX_QUESTION]+("…" if len(title)>MAX_QUESTION else ""),
                       refs=response["refs"][:MAX_REFS]))
    if len(recent)>RECENT:
        item = recent.pop(0)
        key = item["focus"]
        older[key] = dict(count=older.get(key,{}).get("count",0)+1,
                          label=item["label"],refs=item["refs"])
    return dict(recent=recent,older=older,count=memory.get("count",0)+1)


def resolve(memory, body):
    """Resolve ellipsis from the current snapshot only, never from a parent or sibling."""
    recent = memory.get("recent",[])
    if not recent:
        return body
    text = body.question
    if ORIGINAL.search(text) and not re.search(r"E\d+\.\d+|文献|指南|论文",text,re.I):
        topic = next((k for k,pattern in TOPICS.items() if re.search(pattern,text,re.I)),None)
        if topic:
            item = next((r for r in reversed(recent) if r["focus"]==topic),memory.get("older",{}).get(topic))
            # A different topic must never inherit the last answer's source numbers.
            return body.model_copy(update={"previous":topic,"refs":item["refs"] if item else []})
    if not body.previous and not body.refs:
        return body.model_copy(update={"previous":recent[-1]["focus"],"refs":recent[-1]["refs"]})
    return body


def recall(memory):
    if not memory.get("count"):
        return ["本版还没有可回顾的追问。"]
    messages = ["本版共 "+str(memory["count"])+" 次追问。以下为问题摘要，不参与病例判断。"]
    if memory["older"]:
        messages.append("较早的主题　"+"、".join(
            item["label"]+f'（{item["count"]} 次）' for item in memory["older"].values()))
    messages.extend("曾问　"+item["question"] for item in memory["recent"])
    return messages


def _facts(report, names):
    # Do not copy historical note text, identifiers or source numbers into a new report.
    rows = {}
    for role in report["roles"]:
        for field in role.get("fields",[]):
            label = field["label"]
            if label not in {"报告尺寸","目标号","标本号","侧别"} and not label.endswith("日期"):
                continue
            key = (names[role["role"]],label)
            rows.setdefault(key,[]).append((field["value"],field["ref"]))
    for lab in report.get("labs",{}).get("lines",[]):
        analyte = case_metrics.ANALYTE.match(lab["text"])
        if analyte and lab["refs"]:
            # Compare the structured text verbatim, without computing a new trend.
            rows[("检验记录",analyte["name"])] = [(lab["text"][analyte.end():].strip(),lab["refs"][0])]
    return rows


def compare(previous, current, names):
    """Keep a small direct-parent comparison separate from the current clinical report."""
    old, new = previous["case"], current["case"]
    if (old["number"]!=new["number"] or new["parent"]!=previous["room"]
            or new["revision"]!=old["revision"]+1):
        raise ValueError("case lineage mismatch")
    before, after = _facts(previous,names), _facts(current,names)
    evidence = {row["id"] for row in current["evidence"]}
    lines = []
    if previous["blocked"]!=current["blocked"]:
        lines.append(dict(text="导出状态由"+("暂停变为待人工复核。" if previous["blocked"] else "待人工复核变为暂停。"),refs=[]))
    for key in sorted(before.keys() | after.keys()):
        left, right = before.get(key,[]), after.get(key,[])
        if Counter(x for x,_ in left)==Counter(x for x,_ in right):
            continue
        name, label = key
        refs = list(dict.fromkeys(ref for _,ref in right if ref in evidence))[:MAX_REFS]
        if not left or not right:
            detail = "本版新增记录" if right else "本版未提取到，需核实原件"
        elif name=="检验记录":
            detail = "检验记录有变化，请对照两版的日期、单位和原件"
        elif len(left)==len(right)==1 and label not in {"标本号","目标号"}:
            detail = f"上版 {left[0][0]}，本版 {right[0][0]}"
        else:
            detail = "记录有变化，请核对两版原文"
        lines.append(dict(text=f"{name} · {label}　{detail}。",refs=refs))
    return dict(revision=old["revision"],lines=lines[:8],more=len(lines)>8)
