"""Append original records to a local case without granting new image operations."""
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import case_archive, case_facts, case_tasks


def next_step(assessment, plan, blocked, issues):
    """Return a single actionable suggestion, never a pre-approved operation."""
    if blocked:
        reason=next((x["message"] for x in issues if x["severity"]=="error"),"请核对未完成的模型步骤。")
        return dict(kind="revise",role="",text=reason,refs=[])
    needs=assessment.get("needed",[])
    missing={r["target"] for r in plan.get("receipts",[]) if r["status"]=="missing"}
    requested=[r for r in needs if "补充" in r["text"]]
    if requested:
        # Records already held without a matching passage take precedence.
        item=min(requested,key=lambda r:(r["role"] not in missing,
                                        r["role"]=="clinical" and len(requested)>1))
        return dict(kind="append",role=item["role"],text=item["text"],refs=item["refs"])
    if len(assessment.get("binding_options",[]))>len(assessment.get("bindings",[])):
        return dict(kind="bind",role="",text="请对照原图，核实影像区域与报告目标的归属。",refs=[])
    if questions:=assessment.get("questions"):
        return dict(kind="review",role="",text=questions[0]["text"],refs=questions[0]["refs"])
    return dict(kind="verify",role="",text="请核对本次回答与原文，再决定是否导出。",refs=[])


class Document(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    role: Literal["clinical", "pathology", "radiology", "ultrasound"]
    text: str = Field(min_length=1, max_length=24000)


class Binding(BaseModel):
    model_config = ConfigDict(strict=True,extra="forbid")
    image: str = Field(pattern=r"^E[0-9]{1,3}\.1$")
    region: str = Field(pattern="^[1-5]?$")
    target: str = Field(pattern="^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")


class Supplement(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    snapshot: str = Field(pattern="^[a-f0-9]{48}$")
    confirmed: bool
    documents: list[Document] = Field(max_length=6)
    task: case_tasks.Work | None = None
    bindings: list[Binding] = Field(default_factory=list,max_length=20)

    @model_validator(mode="after")
    def require_confirmation(self):
        if not self.confirmed or not (self.documents or self.bindings or self.task):
            raise ValueError("confirmation required")
        if self.task:
            if ("append" in self.task.steps)!=bool(self.documents):
                raise ValueError("document step mismatch")
            if "search" in self.task.steps and len(self.task.query)<2:
                raise ValueError("search terms required")
        return self


def prepare(previous, request):
    """Only the server may supply prior tool records, role assignments and scope."""
    saved = previous.get("_resume")
    if not saved or previous["blocked"] or saved["incomplete"]:
        raise HTTPException(409, "上版有未完成或被阻断的项目，请用「补充会诊」核对原始资料。")
    allowed = {(row["image"],row["region"],target["target"])
               for row in previous["assessment"].get("binding_options",[]) for target in row["targets"]}
    chosen = set()
    assigned = set()
    for item in request.bindings:
        key = item.image,item.region
        if key in chosen or (*key,item.target) not in allowed:
            raise HTTPException(422,"请从本版原文中为每个影像区域选择一个有效目标。")
        if (item.image,item.target) in assigned:
            raise HTTPException(422,"同一图像的多个区域不能重复关联一个目标，请核对标记或留空。")
        assigned.add((item.image,item.target))
        chosen.add(key)
    sources = list(saved["sources"])
    # Supplementary pictures still occupy their original slots.
    occupied = {s.get("item") for s in [*sources, *previous["evidence"]]}
    free = [n for n in range(1, 7) if n not in occupied]
    if len(request.documents) > len(free):
        raise HTTPException(422, f"本例还可追加 {len(free)} 份原文，请用「补充会诊」调整资料。")
    seen = {case_facts.normalized(src["text"]) for src in sources}
    for doc, item in zip(request.documents, free):
        key = case_facts.normalized(doc.text)
        if key in seen:
            raise HTTPException(422, "存在重复原文，请勿将同一份记录作为不同科室的独立证据。")
        seen.add(key)
        sources.append(dict(role=doc.role, tool="document", item=item, text=doc.text))
    if sum(len(row["text"]) for row in sources) > 160000:
        raise HTTPException(422, "病例文字合计超过 16 万字，请先核对资料范围。")
    team = list(dict.fromkeys([*saved["team"], *(doc.role for doc in request.documents)]))
    task=request.task
    return dict(team=team, automatic=saved["automatic"], question=task.goal() if task else previous["case"]["question"],
                sources=sources, revision_of=request.snapshot,
                reference_query=(task.query if task else (previous.get("literature") or {}).get("query")) or None)


def carry(previous, offset, task=None):
    """Renumber retained evidence in this version. Never carry previews or conclusions."""
    roles = {m["id"]: m["role"] for m in previous["case"]["manifest"]}
    readings = {r["ref"]: r for r in previous["readings"]}
    rows = {}
    records, links = [], []
    for original in previous["evidence"]:
        if original["tool"] in case_archive.TEXT:
            continue
        old = original["id"]
        role = roles[old.split(".")[0]]
        ref = f"E{offset + len(links) + 1}.1"
        rows.setdefault(role, []).append(dict(original, id=ref))
        links.append(dict(ref=ref, previous_ref=old, role=role))
        if old in readings:
            fields = {k: v for k, v in readings[old].items() if k not in {"images", "preview", "ref"}}
            records.append(dict(fields, ref=ref))
    if len(records) != len(readings) or (previous["_resume"]["hadImages"] and not links):
        raise HTTPException(409, "上版影像读数不完整，请重新会诊。")
    count = offset - len(previous["_resume"]["sources"])
    version = previous["case"]["revision"]
    message = f"第 {version} 版后追加 {count} 份原文，重新核对各科记录。" if count else f"复核第 {version} 版的影像归属。"
    if task:
        message=f"基于第 {version} 版继续，"+"、".join(case_tasks.LABELS[k] for k in task.steps)+"。"
    if links:
        message += f"沿用上版 {len(links)} 条影像工具记录，未重新分析影像。编号关联仅限文字记录，仍需核实原图归属。"
    revision=dict(revision=version, added=count, links=links, message=message)
    if task:
        revision["steps"]=task.steps
    return rows, records, revision


def changes(previous, pairs, names):
    """Compare relationship states only. Old evidence IDs must never cite this version."""
    old = {tuple(p["roles"]): p for p in previous["assessment"].get("fusion", [])}
    current = {tuple(p["roles"]): p for p in pairs}
    result = []
    for roles in dict.fromkeys([*old, *current]):
        before, after = old.get(roles), current.get(roles)
        if before and after and before["status"] == after["status"]:
            continue
        prior = before["label"] if before else "上版未对照"
        now = after["label"] if after else "本版缺少对照资料"
        label = " ↔ ".join(names[r] for r in roles)
        result.append(dict(text=f"{label} · {prior} → {now}", refs=after["refs"] if after else []))
    return result
