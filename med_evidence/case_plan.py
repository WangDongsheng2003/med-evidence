"""Plan against the selected team, then revisit source text after peer feedback."""
import re

from fastapi import HTTPException

from . import case_metrics, vision


# Priorities influence dispatch and retrieval, never authorize an image operation.
AGENDA = {
    "overview": ("综合核对各科资料", (), r"结论|所见|主诉|提示|标本"),
    "imaging": ("复核放射科工具读数", ("radiology",), r"CT|MRI?|磁共振|胸片|分割|检测|候选|评分"),
    "specimen": ("追溯标本与取材时间", ("clinical","pathology","ultrasound"), r"标本|取材|送检|接收|收样|采样|采集"),
    "target": ("对照目标、部位和侧别", ("radiology","ultrasound","pathology"), r"部位|侧别|目标|病灶|[左右](?:侧|叶)"),
    "measurement": ("核对尺寸与计量单位", ("ultrasound","radiology"), r"尺寸|测量|径线|标定|像素|毫米|厘米|[mc]m\b"),
    "fields": ("对照病理视野与标本记录", ("pathology","clinical"), r"病理|视野|镜下|切片|标本|取材|染色"),
    "history": ("整理病史和检验记录", ("clinical",), r"病史|主诉|入院|检验|化验|症状"),
}


# The chair may prioritize a goal, but cannot silently discard a requested check.
GOALS = {
    "timeline": r"日期|时间线|时间顺序|先后|哪天|按时间|时间轴",
    "linkage": r"标本号|目标号|编号|侧别|同一(?:个)?(?:目标|标本|病灶)|归属|能否关联|对应关系",
    "measurements": r"测量|尺寸|大小|多大|长短径|径线|面积|单位换算|标定",
    "labs": r"检验|化验|血常规|TSH|FT[34]|CRP|血糖|血红蛋白|白细胞|血小板|HbA1c",
}


def objectives(question):
    text = re.sub(r"\s+", "", question)
    requested, excluded = [], []
    negative = r"(?:无需|不要|不用|不必|跳过|(?<![分区识侧])别|不)(?:再|重新)?(?:提取|核对|对照|整理|检查|看|查|比较)?(?:报告|记录|标本|检验|影像)?"
    for key, pattern in GOALS.items():
        if key == "labs":
            pattern += "|" + case_metrics.ANALYTE.pattern
        if re.search(negative + "(?:" + pattern + ")", text, re.I):
            excluded.append(key)
        elif re.search(pattern, text, re.I):
            requested.append(key)
    duration = bool(re.search("取材|采样|采集|送检|接收|收样|标本", text) and
               re.search("多久|几天|间隔|天数|相隔|多少天|时长", text) and
               not re.search(r"(?:不|不要|不用|无需|别|跳过)(?:计算|算|核对)?(?:时间)?间隔",text) and
               not {"timeline", "linkage"}.intersection(excluded))
    size_context = "measurements" in requested or re.search(r"毫米|厘米|像素|影像|px|[mc]m\b", text, re.I)
    units = bool((size_context or "labs" not in requested) and
                 re.search(r"换算|标定|可比|能否比较|单位|能.{0,4}比较|毫米|像素|作差", text) and
                 "measurements" not in excluded and not re.search(r"(?:不要|无需|不用|不|别)(?:做|进行)?(?:单位)?换算",text))
    # Dispatch and collection are different events. Do not substitute endpoints.
    gap = bool(duration and re.search("取材|采样|采集",text) and re.search("接收|收样",text))
    if duration:
        requested.extend(["linkage","timeline"])
    if units:
        requested.append("measurements")
    return dict(requested=list(dict.fromkeys(requested)), excluded=excluded, interval=gap,
                other_interval=duration and not gap, units=units,
                only=bool(requested and re.search(r"(?:只|仅)(?:需|要|做|看|核|想|查|整理|给|算|对|提取|比较)",text)))


def build(body, names, decide, retained=None, *, confirmed_steps=False):
    intent = objectives(body.question)
    # A reviewed continuation is a closed list, even when only a report remains.
    if confirmed_steps:
        intent["only"] = True
    inputs = {k:[] for k in names if k!="qc"}
    for source in body.sources:
        if source.tool not in inputs[source.role]:
            inputs[source.role].append(source.tool)
    for role, rows in (retained or {}).items():
        inputs[role].extend(dict.fromkeys(row["tool"] for row in rows))
    if body.imaging:
        inputs["radiology"].extend(body.imaging.tools())
    if body.histology:
        inputs["pathology"].append("histology")
    active = [k for k in inputs if inputs[k]]
    choices = {key:title for key,(title,roles,_) in AGENDA.items()
               if not roles or any(k in active for k in roles)}
    if not body.imaging and not (retained or {}).get("radiology"):
        choices.pop("imaging",None)
    if not any(set(inputs.get(k,())) & {"measure","box_measure","note","document"}
               for k in ("radiology","ultrasound")):
        choices.pop("measurement",None)
        choices.pop("target",None)
    if "fields" in choices and "pathology" not in active:
        del choices["fields"]
    if "specimen" in choices and not any(k in active for k in ("clinical","pathology")):
        del choices["specimen"]
    focus = {"specimen":"linkage","target":"linkage","history":"labs","measurement":"measurements"}
    for key, goal in focus.items():
        if goal in intent["excluded"] or (intent["only"] and goal not in intent["requested"]):
            choices.pop(key,None)
    # Filter locally. The planner receives topic labels, never the original records.
    for topic in ("specimen","target","history","measurement"):
        if topic not in choices:
            continue
        if topic=="measurement" and any(set(tools) & {"measure","box_measure"} for tools in inputs.values()):
            continue
        pattern = AGENDA[topic][2]
        if not re.search(pattern,body.question,re.I) and not any(
                s.tool in {"note","document"} and re.search(pattern,s.text,re.I) for s in body.sources):
            del choices[topic]
    via = "本机模型"
    try:
        key = decide("你是会诊任务规划员。结合会诊问题和可用资料，选出本轮最优先的任务。"
                     "涉及送检、编号或时间链优先 specimen，视野相似性优先 fields。不能自行授权新工具。",
                     {"问题":body.question,"已选资料类型":{names[k]:v for k,v in inputs.items() if v},
                      "可选任务":choices},list(choices))
        if key not in choices:
            raise ValueError
    except (HTTPException, ValueError, TypeError, vision.Unavailable):
        key = next((k for k in choices if k!="overview" and re.search(AGENDA[k][2],body.question,re.I)), "overview")
        via = "按资料和关键词回退"
    priority = AGENDA[key][1]
    order = list(dict.fromkeys([*(k for k in priority if k in active),*active,*inputs,"qc"]))
    return dict(key=key,goal=choices[key],via=via,order=order,inputs=inputs,updates=[],intent=intent)


def prioritize(plan, group):
    pattern = AGENDA[plan["key"]][2]
    if plan["key"]=="overview":
        return group
    return sorted(group,key=lambda row:not re.search(pattern,row["text"],re.I))


def revisit(plan, role, rows, original, comparisons):
    """One bounded text-only lookup per owner. Never guess a correction."""
    if role=="qc" or not original["refs"]:
        return None
    questions = [c for c in comparisons if c["status"]!="match"]
    if questions:
        related = [c for c in questions if role in c["roles"]]
        if not related:
            return None
        targets = {ref for c in related for ref in c["refs"]}
        matches = [r for r in rows if r["id"] in targets and r["tool"] in {"note","document"}]
        why = "、".join(c["title"] for c in related)
    elif original["status"]=="pending":
        pattern = AGENDA[plan["key"]][2]
        matches = [r for r in rows if r["tool"] in {"note","document"} and r["id"] not in original["refs"]
                   and re.search(pattern,r["text"],re.I)]
        why = "首轮相关性待核，补查原文"
    else:
        return None
    return dict(role=role,reason=why,refs=[r["id"] for r in matches[:2]])
