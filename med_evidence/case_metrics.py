"""Cited measurements from explicitly paired records, without medical interpretation."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
import re

from . import case_facts, case_review


ANALYTE = re.compile(
    r"(?<![a-z0-9])(?P<name>TSH|FT3|FT4|TPOAb|TgAb|HbA1c|WBC|RBC|PLT|HGB|CRP|ALT|AST|GLU|"
    r"促甲状腺激素|游离三碘甲状腺原氨酸|游离甲状腺素|白细胞计数|血红蛋白|血小板计数|空腹血糖)(?![a-z])",re.I)
LAB = re.compile(
    ANALYTE.pattern +
    r"[ \t]*[:：=]?[ \t]*(?P<bound>[<>≤≥]?)[ \t]*(?P<value>\d{1,7}(?:\.\d{1,8})?)(?![\deE]|[.,]\d|\s*[-~～–至]\s*\d)"
    r"\s*(?P<unit>%|(?:[×x*]?\s*10(?:\^?(?:12|9)|¹²|⁹)|[fpnuµμmcdk]?(?:mol|IU|U|g))\s*/\s*[dmµμu]?L(?![a-z]))?",
    re.I)
DAY = re.compile(r"(?:检验|检查|采样|采集|报告|入院)(?:日期|时间)?\s*[:：]?\s*(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})(?!\d)")
HISTORY = re.compile(r"(?:现病史|既往史|过敏史|用药史|主诉)\s*[:：]?\s*[^。；;\n]{1,110}")


def clinical(rows):
    groups = defaultdict(lambda: [[],[]])
    dates = [set(),set()]
    date_refs = {}
    history, alerts, lines = [],[],[]
    for row in rows:
        if row["tool"] not in ("note","document","previous") or row.get("duplicate_of"):
            continue
        old = int(row["tool"]=="previous")
        source = "既往" if old else "本次"
        ref = row["id"]
        for name,day,state in case_facts.events(row):
            if name not in ("检验","检查","采样","采集","报告","入院"):
                continue
            if state=="已记录":
                dates[old].add(day)
                date_refs.setdefault(ref.split(".")[0],ref)
            else:
                alerts.append(dict(text=source+"记录"+state+"，请核对。",refs=[ref]))
        for match in HISTORY.finditer(row["text"]):
            if len(history)<6:
                history.append(dict(text=source+" · "+match[0],refs=[ref]))
        for match in LAB.finditer(row["text"]):
            name = match["name"].upper()
            unit = re.sub(r"\s","",match["unit"] or "").replace("μ","µ")
            groups[name][old].append((match["bound"],match["value"],unit,ref))
    valid_time = not alerts and all(len(ds)==1 for ds in dates)
    reversed_time = valid_time and min(dates[0])<=min(dates[1])
    blocked = bool(reversed_time)
    for name,(current,prior) in groups.items():
        refs = list(dict.fromkeys(item[3] for item in current+prior))
        if max(len(current),len(prior))>1:
            alerts.append(dict(text=name+" 同期有多条记录，请分开核实。",refs=refs[:6]))
            continue
        def display(values):
            op,value,unit,_ = values[0]
            return op+value+" "+(unit or "单位缺失")
        value = name+"　"+("既往 "+display(prior)+"　" if prior else "")+("本次 "+display(current) if current else "")
        if any(not v[2] for v in current+prior):
            alerts.append(dict(text=name+" 缺少可识别的单位，不计算差值。",refs=refs))
        elif current and prior:
            a,b = current[0],prior[0]
            if a[2]!=b[2] or a[0] or b[0]:
                alerts.append(dict(text=name+" 单位不同或含不等号，仅并列显示。",refs=refs))
            elif valid_time and not reversed_time and all(r.split(".")[0] in date_refs for r in refs):
                refs = list(dict.fromkeys([*refs,*(date_refs[r.split(".")[0]] for r in refs)]))
                value += "　差值 "+format(Decimal(a[1])-Decimal(b[1]),"+f")+" "+a[2]
                value += f"（{min(dates[1])} → {min(dates[0])}）"
            else:
                alerts.append(dict(text=name+" 日期顺序或对应关系待核，不计算差值。",refs=refs))
        lines.append(dict(text=value.strip(),refs=refs))
    if any(row["tool"]=="previous" for row in rows):
        if reversed_time:
            alerts.append(dict(text="本次日期未晚于既往日期，请核对两份记录顺序。",refs=[
                r["id"] for r in rows if DAY.search(r["text"])][:6]))
        elif not valid_time:
            alerts.append(dict(text="日期缺失或存在多个时间点，请核实本次与既往的对应关系。",refs=[]))
    return dict(history=history,lines=lines,alerts=alerts[:12],blocked=blocked)


def compare(readings):
    rows = []
    prior = {r["tool"]:r for r in readings if r.get("prior")}
    for row in readings:
        if row.get("prior") or row["tool"] not in prior:
            continue
        old = prior[row["tool"]]
        refs = [old["ref"],row["ref"]]
        if row.get("resolution")!=old.get("resolution"):
            rows.append(dict(text="两期分割分辨率不同，仅并列查看。",refs=refs))
            continue
        before,now = old.get("values",{}),row.get("values",{})
        score = row["tool"]=="cxr"
        unit = "未校准分数" if score else "体积估算（mL）"
        common = [k for k in now if k in before]
        if not common:
            rows.append(dict(text="两期没有共同的可比标签，不能将缺失值视为零。",refs=refs))
            continue
        for name in common:
            a,b = now[name],before[name]
            rows.append(dict(text=f"{name} · {unit}　既往 {b:.3f}　当前 {a:.3f}　差值 {a-b:+.3f}",refs=refs))
        if set(before)!=set(now):
            rows.append(dict(text="部分标签只在一期出现，未将缺失值按零处理。",refs=refs))
    return rows


DIMENSIONS = re.compile(
    r"(?<![\d.])\d{1,6}(?:\.\d{1,6})?(?:\s*[×xX*]\s*\d{1,6}(?:\.\d{1,6})?){1,2}"
    r"\s*(?:mm|cm|毫米|厘米)(?![a-zA-Z0-9²³])", re.I)


def _period(rows):
    """One short, explicit target per examination. Do not guess from row order."""
    text = "\n".join(row["text"] for row in rows)
    # Only a standalone heading on a prior record denotes the document type.
    # A comparison embedded in a sentence can refer to another examination.
    if rows and rows[0]["tool"]=="previous":
        text = re.sub(r"^\s*(?:模拟)?(?:既往|上次|前次)(?:超声|放射科|放射|CT|MRI)(?:检查)?(?:报告|记录)?\s*[。:：\n]", "", text, count=1)
    ids = list(case_review.identifiers(text))
    days = [(day,state) for name,day,state in case_facts.events(dict(text=text)) if name=="检查"]
    sizes = list(DIMENSIONS.finditer(text))
    sides = set(case_review.SIDES.findall(text))
    organs = set(re.findall("甲状腺|乳腺|肺|肾|肝|前列腺|胰腺|子宫|卵巢",text))
    result = {"病例号":{v for k,v in ids if k=="病例号"},"目标号":{v for k,v in ids if k=="目标号"},
              "侧别":sides,"器官":organs,"date":None,"size":None}
    if len(days)==1 and days[0][1]=="已记录":
        result["date"] = days[0][0]
    if (len(sizes)!=1 or len(case_review.IDENTITY.findall(text))!=len(ids)
            or case_facts.status(text)!="已记录" or case_facts.NEGATED_SITE.search(text)
            or re.search(r"多个|多发|另见|双侧|既往|上次|前次|原为|曾为|约|大于|小于|[<>±~≈≥≤]",text)):
        return result
    match = sizes[0]
    before,after = text[:match.start()],text[match.end():]
    clause = re.split(r"[。；;\n]",before)[-1]
    if (not any(k=="目标号" for k,_ in case_review.identifiers(clause))
            or not case_review.SIDES.search(clause)
            or re.search(r"[\d.xX×*+\-]\s*$",before) or re.match(r"\s*[xX×*]",after)
            or re.search(r"\d\s*(?:mm|cm|厘米|毫米)",before+after,re.I)):
        return result
    values = [Decimal(n) for n in re.findall(r"\d+(?:\.\d+)?",match[0])]
    if min(values)>0:
        result["size"] = (len(values),max(values)*(10 if match[0].lower().endswith(("cm","厘米")) else 1))
    return result


def report_trends(sources, comparisons, names):
    result = []
    for role in ("ultrasound","radiology"):
        records = sources.get(role,[])
        old = [r for r in records if r["tool"]=="previous"]
        if not old:
            continue
        now = [r for r in records if r["tool"] in {"note","document"}]
        refs = [r["id"] for r in old+now]
        label = names[role]+"报告 · "
        if len(old)!=1 or len(now)!=1 or any(r.get("duplicate_of") for r in old+now):
            result.append(dict(text=label+"请各提供一条独立的单目标短记录，暂不作差。",
                               refs=[old[0]["id"],now[0]["id"]]))
            continue
        a,b = _period(old),_period(now)
        keys = ("病例号","目标号","器官","侧别")
        conflict = [k for k in keys if a[k] and b[k] and a[k]!=b[k]]
        missing = [k for k in keys if len(a[k])!=1 or len(b[k])!=1]
        if conflict:
            msg = "、".join(conflict)+"不一致，暂停比较，请核对两期原件。"
            comparisons.append(dict(status="conflict",title=label+"两期资料冲突",message=msg,
                                    roles=[role],refs=refs))
        elif missing:
            msg = "请核实唯一的"+"、".join(missing)+"，暂不作差。"
        elif not a["date"] or not b["date"] or a["date"]>=b["date"]:
            msg = "检查日期缺失、存疑或顺序错误，暂不作差。"
        elif not a["size"] or not b["size"] or a["size"][0]!=b["size"][0]:
            msg = "请核实尺寸维度、单位及限定词，确保目标号、侧别和尺寸在同一句，暂不作差。"
        else:
            old_mm,new_mm = a["size"][1],b["size"][1]
            target = next(iter(a["目标号"]))
            msg = (f'目标号 {target} · 报告最大径　{a["date"]} {old_mm:f} mm → '
                   f'{b["date"]} {new_mm:f} mm，差值 {new_mm-old_mm:+f} mm。仅对照原文读数。')
        result.append(dict(text=label+msg,refs=refs))
    return result


def reported_dimensions(evidence, structured):
    """Preserve all qualifiers. A quoted dimension never becomes a measured target."""
    covered = {f["ref"] for _, f in structured if f["label"] == "报告尺寸"}
    for row in evidence:
        if row["tool"] not in {"note","document"} or row["id"] in covered or row.get("duplicate_of"):
            continue
        for sentence in re.split(r"[。；;\n]", row["text"]):
            if DIMENSIONS.search(sentence):
                yield dict(text="原文尺寸（对象待核）　"+sentence.strip(),refs=[row["id"]])


def check_units(rows):
    """Distinguish image pixels from physical dimensions; never infer pixel spacing."""
    pixel, physical = [], []
    for row in rows:
        if re.search(r"\d\s*(?:px|像素)",row["text"],re.I):
            pixel.extend(row["refs"])
        if re.search(r"\d\s*(?:mm|cm|毫米|厘米)",row["text"],re.I):
            physical.extend(row["refs"])
    if pixel:
        message = ("影像只有像素读数，报告有物理尺寸，不能直接比较或作差。" if physical else
                   "当前读数以像素表示，不能直接换算为毫米。")
        message += "请先核对原图标定与测量对象。"
    elif physical:
        message = "记录含物理尺寸，不能据此反推像素间距。比较前仍需核实测量对象和方向。"
    else:
        return []
    return [dict(text=message,refs=list(dict.fromkeys(pixel[:3]+physical[:3])))]


def linked_dates(comparisons, events, links, first):
    """Require a single cross-checked collection and receipt in the selected evidence."""
    if any(c["status"]=="conflict" for c in comparisons):
        return None
    source = next((c for c in comparisons if c["status"]=="match" and c["title"]=="标本时间顺序"),None)
    if not source or any(first[k].get("clipped") or first[k]["status"]!="evidence" for k in source["roles"]):
        return None
    if not any(row["status"]=="match" and row["text"].startswith("标本号记录相同")
               and set(row["refs"])<=set(source["refs"]) for row in links):
        return None
    available = {ref for event in events for ref in event["refs"]}
    values = [f for k in source["roles"] for f in first[k]["fields"]
              if f["ref"] in source["refs"] and f["ref"] in available and
              f["label"] in (("接收日期","收样日期") if k=="pathology" else ("取材日期","采样日期","采集日期"))]
    start = [f["value"] for f in values if f["label"] in ("取材日期","采样日期","采集日期")]
    end = [f["value"] for f in values if f["label"] in ("接收日期","收样日期")]
    if len(start)!=1 or len(end)!=1 or start[0]>end[0]:
        return None
    return start[0],end[0],source["refs"]


def specimen_interval(dates):
    if not dates:
        return []
    start,end,refs = dates
    days = (date.fromisoformat(end)-date.fromisoformat(start)).days
    return [dict(text=f"标本号一致。取材日期为 {start}，接收日期为 {end}，按日历日期相隔 {days} 天。",
                 refs=refs)]


def check_sources(items,proof):
    valid = {r["id"] for r in proof}
    return all(ref in valid for item in items for ref in item["refs"])
