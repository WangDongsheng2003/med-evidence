"""Reconstruct report observations from cited text, without using model prose as data."""
from collections import defaultdict
from decimal import Decimal
import re

from . import case_facts, case_review

ROLES = {"ultrasound":"超声科", "radiology":"放射科"}
NUM = r"\d{1,5}(?:\.\d{1,5})?"
UNIT = r"(?:mm|cm|毫米|厘米)"
# Each axis can have its own unit. A single final unit applies to the whole tuple.
AXES = re.compile(
    rf"(?<![\d.×*xX+-]){NUM}\s*{UNIT}?(?:(?:\s*[×xX*✕]\s*|\s*[，,、]\s*(?:宽|厚|短径|前后径|横径)(?:约|为|约为)?\s*)"
    rf"{NUM}\s*{UNIT}?){{1,2}}(?![A-Za-z0-9.²³])",re.I)
VALUE = re.compile(rf"({NUM})\s*({UNIT})?",re.I)
ORGAN = re.compile("甲状腺|乳腺|前列腺|胰腺|子宫|卵巢|肝|肺|肾")
LEVEL = re.compile("上极|下极|中部|上段|中段|下段|上叶|中叶|下叶|上份|下份")
DOUBT = re.compile(r"约|估计|大致|近似|大于|小于|[<>±~≈≥≤～]|多发|多个|另见|双侧|既往|上次|原为|曾为|前次|较前|考虑|可疑|疑似|待查|不除外|至\s*\d")
LIMIT = 36
MODALITY_NAMES = {"磁共振":"MRI","MR":"MRI","彩超":"超声","胸片":"X线","DR":"X线"}


def dimensions(sentence):
    matches = list(AXES.finditer(sentence))
    if len(matches)!=1:
        return None
    m = matches[0]
    before,after = sentence[:m.start()],sentence[m.end():]
    if (re.search(r"[\d.×*xX+~～—-]\s*$",before) or re.match(r"\s*[×xX*✕]",after)
            or re.search(r"(?<![a-zA-Z])(?:px|像素|百分比)",sentence,re.I)
            or re.search(rf"\d\s*{UNIT}",before+" "+after,re.I)):
        return None
    parts = VALUE.findall(m[0])
    if not parts[-1][1] or (any(u for _,u in parts[:-1]) and not all(u for _,u in parts)):
        return None
    values = [Decimal(n)*(10 if (unit or parts[-1][1]).lower() in ("cm","厘米") else 1)
              for n,unit in parts]
    if min(values)<=0:
        return None
    return [format(v,"f") for v in values]


def _headers(rows):
    numbers,dates = {},{}
    unsafe = False
    for row in rows:
        text = row["text"]
        for key,value in case_review.identifiers(text):
            if key=="病例号":
                numbers.setdefault(value,row["id"])
        for name,day,state in case_facts.events(row):
            if name=="检查":
                unsafe |= state!="已记录"
                dates.setdefault(day,row["id"])
    number = next(iter(numbers),"") if len(numbers)==1 else ""
    day = next(iter(dates),"") if len(dates)==1 and not unsafe else ""
    return number,day,[r for r in (numbers.get(number),dates.get(day)) if r]


def read(sources):
    rows,clipped = [],False
    for role in ROLES:
        files = defaultdict(list)
        for row in sources.get(role,[]):
            if row["tool"] in ("document","note","previous") and not row.get("origin") and not row.get("duplicate_of"):
                files[row["id"].split(".")[0]].append(row)
        for group in files.values():
            number,day,header = _headers(group)
            modalities = {m.upper() for row in group for m in re.findall(
                r"(?<![A-Za-z])(?:CT|MRI?|PET|DR)(?![A-Za-z])|磁共振|胸片|X线|超声|彩超",row["text"],re.I)}
            normalized = {MODALITY_NAMES.get(m,m) for m in modalities}
            mode = next(iter(normalized)) if len(normalized)==1 else ""
            for row in group:
                for part in re.split(r"[。；;\n]",row["text"]):
                    sentence = part.strip()
                    if not sentence or case_facts.NEGATED_SITE.search(sentence):
                        continue
                    dims = dimensions(sentence)
                    if not dims or (not ORGAN.search(sentence) and not re.search("结节|目标号|病灶|包块|肿物",sentence)):
                        continue
                    if len(rows)>=LIMIT:
                        clipped=True
                        break
                    ids = [v for k,v in case_review.identifiers(sentence) if k=="目标号"]
                    target = ids[0] if len(ids)==1 else ""
                    side = set(case_review.SIDES.findall(sentence))
                    organs = set(ORGAN.findall(sentence))
                    levels = set(LEVEL.findall(sentence))
                    side = next(iter(side))+"侧" if len(side)==1 else ""
                    organ = next(iter(organs)) if len(organs)==1 else ""
                    level = next(iter(levels)) if len(levels)==1 else ""
                    uncertain = (case_facts.status(sentence)!="已记录" or bool(DOUBT.search(sentence))
                                 or len(levels)>1 or len(ids)>1 or len(normalized)>1)
                    site = " ".join(v for v in (organ,side,level) if v)
                    label = " · ".join(v for v in (day or "日期待核","目标号 "+target if target else "未指定目标号",
                                                   site," × ".join(dims)+" mm" if not uncertain else "限定描述，见原句") if v)
                    refs = list(dict.fromkeys([row["id"],*header]))
                    rows.append(dict(role=role,ref=row["id"],refs=refs,prior=row["tool"]=="previous",
                                     day=day,case=number,target=target,organ=organ,side=side,level=level,
                                     mm=dims,mode=mode,uncertain=uncertain,quote=sentence,label=label,
                                     text=ROLES[role]+" · "+label+"　原文「"+sentence+"」"))
    return rows,clipped


def compare(rows,clipped):
    """Adjacent examinations only. Never join by proximity, size, or input position."""
    series = defaultdict(list)
    output = []
    for item in rows:
        if item["target"]:
            series[item["role"],item["target"]].append(item)
    for (role,target),items in sorted(series.items()):
        if len(items)<2:
            continue
        items.sort(key=lambda r:r["day"])
        days = [r["day"] for r in items]
        keys = (("case","病例号"),("organ","器官"),("side","侧别"),("level","部位"))
        conflicts = [name for key,name in keys if len({r[key] for r in items if r[key]})>1]
        reason = ""
        if conflicts:
            reason="、".join(conflicts)+"不一致"
        elif clipped or not all(r["case"] and r["organ"] and r["side"] and r["day"] for r in items):
            reason="病例号、检查日期或部位不完整"
        elif len(set(days))!=len(days):
            reason="同一日期有多条同号记录"
        elif len({r["mode"] for r in items if r["mode"]})>1:
            reason="检查方式不同"
        elif any(r["prior"] for r in items[1:]) or (any(r["level"] for r in items) and not all(r["level"] for r in items)):
            reason="既往顺序或部位待核"
        elif len({len(r["mm"]) for r in items})!=1 or any(r["uncertain"] for r in items):
            reason="维度不一致或原文有限定词"
        title = ROLES[role]+" · 目标号 "+target
        if reason:
            refs = list(dict.fromkeys(ref for r in items for ref in r["refs"]))
            output.append(dict(role=role,target=target,conflict=bool(conflicts),refs=refs,
                               text=title+" · "+reason+"，暂不作差。"))
            continue
        for a,b in zip(items,items[1:]):
            x,y = (max(map(Decimal,r["mm"])) for r in (a,b))
            refs = list(dict.fromkeys(a["refs"]+b["refs"]))
            text = f'{title} · {a["day"]} {x:f} mm → {b["day"]} {y:f} mm，最大径差值 {y-x:+f} mm。'
            output.append(dict(role=role,target=target,conflict=False,text=text,refs=refs))
    return output


def build(sources):
    rows,clipped = read(sources)
    # Retain the strict legacy comparison for a single explicit current/prior pair.
    paired = {k for k in ROLES if any(r["tool"]=="previous" for r in sources.get(k,()))
              and len([r for r in rows if r["role"]==k])<=2
              and len([r for r in sources[k] if r["tool"] in ("note","document","previous")])==2}
    changes = compare([r for r in rows if r["role"] not in paired],clipped)
    return dict(rows=rows,changes=changes,clipped=clipped)


def verify(index,proof,owners,sources):
    """Regenerate all displayed numbers, quotes and links from the cited originals."""
    originals = {r["id"]:r for group in sources.values() for r in group}
    cited = {r["id"]:r for r in proof}
    return index==build(sources) and all(
        ref in cited and cited[ref]==originals.get(ref) and owners.get(ref)==item["role"]
        for item in index["rows"] for ref in item["refs"])


def concise(assessment):
    """Remove repetitions without hiding independent sources or qualifiers."""
    seen = set()
    def take(items):
        for item in items:
            key = ("".join(item["text"].split()).removesuffix("。请核实测量对象。"), tuple(sorted(item["refs"])))
            if key not in seen:
                seen.add(key)
                yield item
    answer = assessment["answer"]
    answer["lines"] = list(take(answer["lines"]))
    # Keep the complete, audited lines for follow-up tools and old archives.
    index=assessment.get("targets",{})
    pixel_refs={ref for line in assessment["limits"] if line["text"].startswith("未标定，仅记录像素")
                for ref in line["refs"]}
    def useful(item):
        text=item["text"]
        if text=="目前缺少跨科对照资料，不能据此完成独立交叉核对。" and len(assessment["coverage"])==1:
            return False
        if text.startswith("当前读数以像素表示，不能直接换算为毫米。") and set(item["refs"])<=pixel_refs:
            return False
        if not index.get("rows"):
            return True
        if "摘录　" in text and text.partition("摘录　")[2].strip() in ("模拟超声报告","超声报告","放射报告"):
            return False
        if "报告记录　" in text:
            for row in index["rows"]:
                if row["ref"] not in item["refs"] or row["uncertain"]:
                    continue
                dims=dimensions(text)
                if dims and list(map(Decimal,dims))==list(map(Decimal,row["mm"])) and (
                        not row["target"] or "目标号 "+row["target"]+" · " in text):
                    return False
        return True
    assessment["display_lines"] = [item for item in take(assessment["lines"]) if useful(item)]
    assessment["actions"] = list(dict.fromkeys(assessment["actions"]))
