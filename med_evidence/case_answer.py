"""Compose a short, cited reply without handing numbers or QC decisions to the model."""
import re

from fastapi import HTTPException

from . import assistant, case_actions, vision


def coverage(proof,owners,names):
    """Describe actual inputs separately from invited departments and background references."""
    inputs = {}
    for row in proof:
        role = owners[row["id"]]
        if role=="qc" or row.get("duplicate_of"):
            continue
        tool = row["tool"]
        label = {"note":"文字记录","document":"转录文字" if row.get("ocr_reviewed") else "文档",
                 "previous":"既往记录","measure":"分割测量","box_measure":"框选测量",
                 "quality":"序列检查","slide":"图块检查","vision":"预览观察",
                 "histology":"局部视野检索"}.get(tool,"专科工具")
        files = inputs.setdefault(role,{}).setdefault(label,{})
        files.setdefault(row["id"].split(".")[0],row["id"])
    return [dict(text=names[role]+" · "+"、".join(k+(f" {len(v)} 份" if len(v)>1 else "") for k,v in labels.items()),
                 refs=[ref for files in labels.values() for ref in files.values()])
            for role,labels in inputs.items()]


def limitations(proof):
    rows = []
    for row in proof:
        if row["tool"]=="slide" and row["text"].startswith("染色未确认，"):
            rows.append(dict(text="染色未确认，仅检查图块显示范围，未运行 H&E 相似视野检索。",refs=[row["id"]]))
        if row["tool"] in ("measure","box_measure"):
            provenance=next((line for line in row["text"].splitlines()
                             if line.startswith(("手动标尺 · ","DICOM ","NIfTI pixdim · "))),None)
            if provenance:
                rows.append(dict(text=provenance,refs=[row["id"]]))
            elif re.search(r"\d\s*px\b",row["text"]):
                rows.append(dict(text="未标定，仅记录像素。不能换算毫米或与报告尺寸直接作差。",refs=[row["id"]]))
    return rows


def compose(question, plan, sections, assessment, comparisons, readings, choose, guard):
    intent = plan["intent"]
    results = {s["key"]: s["rows"] for s in sections}
    fixed, candidates = [], {}

    def include(key, text, refs=(), *, essential=False):
        if not text or len(text)>240:
            return
        row = dict(text=text, refs=list(dict.fromkeys(refs)))
        if essential:
            fixed.append(row)
        elif key not in candidates:
            candidates[key] = row

    for item in comparisons:
        if item["status"]=="conflict":
            include("conflict", item["message"], item["refs"], essential=True)
            break
    if not fixed and intent["interval"] and not results.get("interval"):
        event = next((item for item in comparisons if item["title"]=="事件状态待核对"),None)
        if event:
            include("uncertain",event["message"],event["refs"],essential=True)
    if plan["failures"]:
        failure = plan["failures"][0]
        include("failure",failure["label"]+"没有完成。"+failure["action"],essential=True)
    failed = next((step for step in plan["actions"] if step["state"]=="失败"),None)
    if failed:
        include("partial",failed["hint"],essential=True)
    if intent.get("other_interval"):
        include("unsupported",case_actions.OTHER_INTERVAL,essential=True)
    if not fixed and re.search("两期|既往|上次|变化|差值|对比|对照|比较|多次|历次|随访|趋势",question):
        for row in assessment.get("targets",{}).get("changes",[]):
            include("series",row["text"],row["refs"],essential=True)
        for row in assessment.get("report_pairs",[]):
            include("pair",row["text"],row["refs"],essential=True)
    for key in ("interval","units"):
        if not intent[key]:
            continue
        if results.get(key):
            row = results[key][0]
            include(key,row["text"],row["refs"],essential=True)
        else:
            include(key,case_actions.EMPTY_HINTS[key],essential=True)
    for row in results.get("measurements",[]):
        if row["text"].startswith("工具读数"):
            match = re.search(r"(?:中心长短径|长短径|中心径|长径)\s*\d+(?:\.\d+)?(?:\s*[×xX]\s*\d+(?:\.\d+)?)?\s*(?:px|mm|毫米|像素)",row["text"])
            if match:
                value = match[0]
                label = re.search(r"区域\s*\d+",row["text"])
                target = label[0]+" " if label else "所选区域"
                limit = "。未标定，仅供像素核对" if re.search("px|像素",value) and not intent["units"] else ""
                include("image",target+"的"+value+limit+"。",row["refs"])
        else:
            include("size",row["text"]+"。请核实测量对象。",row["refs"])
    if results.get("raw_sizes"):
        row = results["raw_sizes"][0]
        include("original",row["text"]+"。这条记录不能代替影像测量。",row["refs"])
    if results.get("labs"):
        row = results["labs"][0]
        include("labs","检验记录中，"+row["text"].rstrip("。")+"。",row["refs"])
    if not intent["only"]:
        for record in readings:
            if record["tool"]=="histology":
                found = re.search(r"抽取 (\d+) 个视野",record["text"])
                if found:
                    include("fields",f"病理科对照了 {found[1]} 个视野，相似度仅用于查找图块。",[record["ref"]])
            elif not record.get("prior"):
                include("scan","放射科已取得"+assistant.TOOLS[record["tool"]]+"结果，具体读数见工具记录。",[record["ref"]])
    if not intent["interval"] and results.get("timeline"):
        rows = results["timeline"]
        include("dates","按原文日期，"+"，".join(r["text"] for r in rows[:3])+"。",
                [ref for r in rows[:3] for ref in r["refs"]])
    pairs = assessment.get("fusion",[])
    pair = next((p for p in pairs if p["status"] in ("review","unlinked")),None)
    specific_link_gap = pair and not fixed and (not intent["only"] or "linkage" in intent["requested"])
    if specific_link_gap:
        include("missing",pair["action"],pair["refs"],essential=True)
    elif not pair and not fixed and results.get("linkage"):
        match = next((r for r in results["linkage"] if r["status"]=="match"),None)
        if match:
            include("link",match["text"],match["refs"])
    for step in plan["actions"]:
        if step["state"]=="没有命中" and step["key"] in intent["requested"]:
            if step["key"]=="measurements" and results.get("raw_sizes"):
                continue
            if step["key"]=="linkage" and (specific_link_gap or intent["interval"]):
                continue
            include("gap",step["hint"],essential=True)
            break
    if not candidates and not fixed:
        row = next((r for r in assessment["lines"] if r["refs"] and len(r["text"])<=200),None)
        if row:
            include("record",row["text"],row["refs"])

    # Ordering is the only decision delegated here. Mandatory caveats stay at the front.
    keys = list(candidates)
    via = "依据汇总"
    if len(keys)>1 and len(fixed)<3:
        guard()
        try:
            selected = choose("选择最直接回答问题的一条记录作为回答的首项，不改写内容。",
                              {"问题":question,"已核对条目":{k:r["text"] for k,r in candidates.items()}},keys.copy())
            if selected not in keys:
                raise ValueError
            keys.remove(selected)
            keys.insert(0,selected)
            via = "本机模型选取重点"
        except (HTTPException, vision.Unavailable, ValueError, TypeError, KeyError, IndexError, TimeoutError):
            via = "按依据顺序汇总"
        guard()
    return dict(via=via,lines=(fixed+[candidates[k] for k in keys])[:4])
