"""Local review of longitudinal reports. No model output enters the measurements."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import case_facts, case_review, report_tools

LABELS = {"ultrasound": "超声科", "clinical": "临床科", "radiology": "放射科", "pathology": "病理科"}
MAX_DOCUMENTS = 12


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    role: Literal["ultrasound", "clinical", "radiology", "pathology"]
    text: str = Field(min_length=1, max_length=report_tools.MAX_TEXT)
    ocr: bool = False


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    documents: list[Document] = Field(min_length=1, max_length=MAX_DOCUMENTS)
    revision: str = Field(default="", max_length=64)
    groups: list[list[str]] = Field(default_factory=list, max_length=60)
    confirmed: bool = False
    compare: bool = True


def _dates(text, role):
    events = list(case_facts.events({"text": text}))
    order = {"ultrasound": ["检查"], "radiology": ["检查"], "clinical": ["检验", "采样", "取材", "穿刺", "检查", "入院"],
             "pathology": ["接收", "收样", "取材", "检查"]}[role]
    for label in order + ["报告"]:
        days = {(day, state) for key, day, state in events if key == label}
        if days:
            day, state = next(iter(days))
            if len(days) == 1 and state == "已记录":
                return label, day
            return label, ""
    return "", ""


def _ids(text, key):
    return sorted({value for name, value in case_review.identifiers(text) if name == key})


def _candidates(text, day, ref):
    parsed = report_tools.extract_nodules(text)
    for row in parsed["rows"]:
        quote = row["quote"]
        reasons = row["warnings"]
        targets = _ids(quote, "目标号")
        if len(targets) > 1 or (not targets and re.search(r"(目标|结节|病灶)(编号|号|ID)", quote, re.I)):
            reasons.append("目标编号待核")
        if not day:
            reasons.append("未确认唯一检查日期")
        if not row["site"]:
            reasons.append("位置待核")
        if (("甲状腺" not in quote and ("甲状腺" not in text or re.search("乳腺|肝脏|肾脏|颈动脉|肺部", text)))
                or re.search("甲状旁腺|乳腺|肝[脏左右]|肾[脏左右]|肺[左右]|[左右][肝肾肺]", quote)):
            reasons.append("无法确认是甲状腺目标")
        if (case_facts.status(quote) != "已记录" or
                re.search(r"小于|大于|不超过|不足|至少|至多|既往|上次|前次|原为|曾为|[<>≤≥±~≈～]\s*\d", quote)):
            reasons.append("含限定值、既往记录或未确认描述")
        row.update(key=f"{ref}.{row['id']}", ref=ref, date=day, target=targets[0] if len(targets)==1 else "")
    return parsed


def _parse(doc, ref):
    text = doc.text
    if not text.strip():
        raise ValueError("资料不能为空。")
    kind, date = _dates(text, doc.role)
    # Keep line numbers consistent with the editor, including blank lines.
    lines = [dict(id=f"{ref}.L{n}", tool="document", text=line)
             for n, line in enumerate(text.splitlines(), 1) if line.strip()]
    body = [row for row in lines if not re.fullmatch(
        r"\s*(?:甲状腺)?(?:超声|彩超|病理|放射科|临床|检验)(?:检查)?(?:报告|记录|报告单)[：:]?\s*", row["text"])]
    fields, clipped = case_review.extract(doc.role, body)
    notes = [item for item in fields if item["label"] in dict(case_review.FIELDS[doc.role])]
    cases = _ids(text, "病例号")
    warnings = []
    if not date:
        warnings.append("日期缺失、存在歧义或未完成，请核对原件")
    if clipped:
        warnings.append("摘要仅显示部分字段，请展开原文")
    parsed = dict(rows=[], alerts=[])
    if doc.role == "ultrasound" and re.search("甲状腺(?!素|功能)", text):
        parsed = _candidates(text, date if kind=="检查" else "", ref)
    elif doc.role == "ultrasound" and "结节" in text:
        warnings.append("未明确甲状腺部位，保留文字，不对比尺寸")
    item = dict(ref=ref, role=doc.role, date=date, kind=kind, cases=cases, notes=notes, ocr=doc.ocr,
                rows=parsed["rows"], warnings=warnings+parsed["alerts"])
    return item, fields


def _verify(documents, items, fields):
    checks = []
    def issue(status, title, message, refs):
        checks.append(dict(status=status,title=title,message=message,refs=refs))

    cases = {value for item in items for value in item["cases"]}
    refs = [item["ref"] for item in items]
    if len(cases)>1:
        issue("conflict", "病例号不一致", "请将不同病例分开处理。", [i["ref"] for i in items if i["cases"]])
        return checks
    missing = [i["ref"] for i in items if not i["cases"]]
    if missing and len(items)>1:
        issue("review", "病例归属待确认", "缺少可核对的病例号，请对照原件确认同一人。", missing)

    # Compare source facts only. Repeated visits to one department are distinct
    # records; several different specimens over time need separate review.
    seen, records, names = {}, {}, {}
    for doc, item, facts in zip(documents, items, fields):
        ref = item["ref"]
        key = case_facts.normalized(doc.text)
        if key in seen:
            issue("conflict", "重复资料", "请移除重复原文，不能重复计入。", [seen[key], ref])
        seen[key] = ref
        records[ref] = dict(fields=[f for f in facts if f["label"]!="病例号"], refs=[ref])
        names[ref] = LABELS[item["role"]] + " " + ref

    # Check the complete texts for incompatible sides assigned to a named
    # target even when the compact departmental excerpts have been truncated.
    sides = defaultdict(lambda: defaultdict(set))
    for doc, ref in zip(documents, refs):
        for clause in re.split(r"[。；;\n]", doc.text):
            for part in case_facts.active_sites(clause):
                targets = _ids(part, "目标号")
                if len(targets)==1:
                    for side in case_review.SIDES.findall(part):
                        sides[targets[0]][side].add(ref)
    for target, by_side in sides.items():
        if len(by_side)>1:
            issue("conflict", "同号目标侧别冲突", f"目标号 {target} 同时出现左、右侧，请核对原件。",
                  sorted(set.union(*by_side.values())))

    if len(set(d.role for d in documents))>1:
        # Preserve the clinical/pathology pairing used by the specimen checks.
        for role in ("clinical", "pathology"):
            keys = [i["ref"] for i in items if i["role"]==role]
            if len(keys)==1:
                records[role] = records.pop(keys[0])
                names[role] = names.pop(keys[0])
        for check in case_review.cross_check(records, names):
            if check["status"]=="match" and check["title"]!="标本时间顺序":
                continue
            if check["title"]=="侧别待核对" and any(len({f["value"] for f in row["fields"]
                    if f["label"]=="侧别"})>1 for row in records.values()):
                check.update(status="review", message="原文涉及多个部位，请逐项核对。各科条目分开保留。")
            checks.append(check)
        if not any(f["label"]=="目标号" for group in fields for f in group):
            issue("review", "跨科目标未关联", "未找到明确目标编号，各科原文独立列出。", refs)
    return checks


def _compatible(rows):
    return (len(rows)>=2 and all(not r["warnings"] and r["maximum_mm"] for r in rows)
            and len({r["date"] for r in rows})==len(rows)
            and len({r["site"][0] for r in rows})==1
            and len({r["target"] for r in rows if r["target"]})<=1
            and len({r["level"] for r in rows if r["level"]})<=1
            and len({len(r["dimensions_mm"]) for r in rows})==1)


def _suggest(rows):
    buckets = defaultdict(list)
    for row in rows:
        if not row["site"]:
            continue
        if row["target"]:
            buckets["id", row["target"]].append(row)
        elif row["level"]:
            buckets["site", row["site"][0], row["level"]].append(row)
    return [[r["key"] for r in group] for group in buckets.values() if _compatible(group)]


def _compare(rows, groups):
    available = {row["key"]: row for row in rows}
    tracks = []
    for group in groups:
        if len(group)>MAX_DOCUMENTS:
            raise ValueError("每个目标每期只能选一条。")
        points = []
        for key in group:
            if key not in available:
                raise ValueError("引用失效或同一条记录重复配对，请重新核对。")
            points.append(available.pop(key))
        if not _compatible(points):
            raise ValueError("每组至少两期，日期不能重复。请核对目标号、位置、维度和单位。")
        points.sort(key=lambda r:r["date"])
        def delta(a,b):
            return float(Decimal(str(b["maximum_mm"]))-Decimal(str(a["maximum_mm"])))
        tracks.append(dict(keys=[p["key"] for p in points], total=delta(points[0],points[-1]),
                           deltas=[delta(a,b) for a,b in zip(points,points[1:])]))
    return tracks


def _summary(items, checks, tracks, rows):
    lines = ["病例资料摘要 · 研究草稿", "仅整理已提供的记录。各科所见独立列出，差值不代表病情变化。"]
    known = [i["date"] for i in items if i["date"]]
    span = f"　有日期的资料 {known[0]} 至 {known[-1]}" if known else ""
    lines.append(f"共 {len(items)} 份资料，{len(items)-len(known)} 份日期待核。"+span)
    lines.extend(["", "检查记录"])
    for item in items:
        ref = item["ref"]
        day = (item["kind"]+" "+item["date"]) if item["date"] else "日期待核"
        lines.append(f'[{ref}] {day} · {LABELS[item["role"]]}' + (" · 核对后转录" if item["ocr"] else ""))
        for row in item["rows"]:
            lines.append(f'  [{row["key"]} 第{row["line"]}行] {row["quote"]}')
            if row["warnings"]:
                lines.append("  待核　"+"；".join(row["warnings"]))
        for note in item["notes"]:
            if not any(note["value"] in r["quote"] for r in item["rows"]):
                lines.append(f'  [{note["ref"]}] 摘录　{note["value"]}')
        if not item["notes"] and not item["rows"]:
            lines.append("  未提取到可摘要的所见，请查阅原文。")
        lines.extend("  待核　"+msg for msg in item["warnings"])
    if tracks:
        lines.extend(["", "人工确认的同一目标 · 报告最大径（mm）"])
        lookup = {r["key"]:r for r in rows}
        for n, track in enumerate(tracks,1):
            lines.append(f'第 {n} 组　末次减首次 {track["total"]:+g} mm')
            for j, key in enumerate(track["keys"]):
                row = lookup[key]
                diff = f'　较上一条 {track["deltas"][j-1]:+g} mm' if j else ""
                lines.append(f'  [{key}] {row["date"]}　{row["site"]}{row["level"]}　{row["maximum_mm"]:g} mm{diff}')
    for label, matches in (("跨科核对", True), ("待核对事项", False)):
        section = [case_review.describe_check(c) for c in checks if (c["status"]=="match")==matches]
        if section:
            lines.extend(["",label,*section])
    return "\n".join(lines)


def review(body):
    if sum(len(d.text) for d in body.documents)>160000:
        raise ValueError("报告文字总计最多 16 万字。")
    if body.groups and (not body.confirmed or not body.compare):
        raise ValueError("请先确认病例、配对及测量方向。")
    version = sha256(Review(documents=body.documents, compare=body.compare).model_dump_json().encode()).hexdigest()
    if body.confirmed and body.revision!=version:
        raise ValueError("资料或任务已变化，请重新整理后再核对。")
    items, fields = zip(*(_parse(doc, f"R{i}") for i,doc in enumerate(body.documents,1)))
    checks = _verify(body.documents, items, fields)
    blocked = any(c["status"]=="conflict" for c in checks)
    ordered = sorted(items, key=lambda item:item["date"] or "9999-99-99")
    rows = [r for item in ordered for r in item["rows"]]
    trace = ["提取科室记录", "整理日期与来源"]
    if rows:
        trace.append("提取甲状腺超声读数")
    if len(items)>1:
        trace.append("核对病例与重复资料")
    if len({item["role"] for item in items})>1 and not any(c["title"]=="病例号不一致" for c in checks):
        trace.append("核对跨科记录")
    suggestions, tracks, summary = [], [], ""
    if blocked:
        trace.append("暂停合并")
    else:
        if body.compare and len({r["date"] for r in rows if not r["warnings"]})>1:
            suggestions = _suggest(rows)
            trace.append("筛选可比记录")
        if body.confirmed:
            if body.groups:
                tracks = _compare(rows, body.groups)
                trace.append("计算已确认差值")
            summary = _summary(ordered,checks,tracks,rows)
            trace.append("生成摘要")
    return dict(revision=version, items=ordered, checks=checks, blocked=blocked, trace=trace,
                suggestions=suggestions, tracks=tracks, summary=summary)
