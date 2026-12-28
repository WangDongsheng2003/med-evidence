"""Bounded follow-up reads for evidence gaps observed during a consultation."""
import re

from . import case_metrics


LABELS = {"site_trace":"回查目标部位原句", "sample_trace":"回查取材与标本原句",
          "slide_trace":"核实图块检查范围","size_context":"分科复核多组尺寸"}
DELEGATES = {"site_trace":("radiology","ultrasound"), "sample_trace":("clinical","pathology"),
             "slide_trace":("pathology",), "size_context":("radiology","ultrasound")}
DESCRIPTIONS = {
    "site_trace":"对照超声与放射报告中的部位、尺寸和多目标原句，不合并目标",
    "sample_trace":"查阅临床和病理的取材、送检或标本记录，保留否定与不确定表述",
    "slide_trace":"回读已完成的图块质量检查范围，不开启染色推理",
    "size_context":"按科室核对多组尺寸的原文与单位，区分不同目标，不能跨报告作差",
}
EMPTY = {"site_trace":"未找到可回查的部位原句，需补充标有目标部位的报告。",
         "sample_trace":"现有原件缺少可核对的取材或标本原句，请补充脱敏取材登记。",
         "slide_trace":"缺少图块检查范围记录，请核实原始图块。",
         "size_context":"未找到可独立核对的尺寸原文，暂不对照。"}
SITE = re.compile(r"部位|侧别|[左右](?:侧|叶|乳|肺|肾|颈)|峡部|目标号|病灶|结节")
SAMPLE = re.compile(r"穿刺|标本|取材|切除|送检|收样|活检|接收|取样")
STOP = re.compile(r"(?:不要|不用|不必|无需|禁止|跳过|(?<![分区识侧])别|不)(?:再|自动|继续)?(?:追加|补查|回查|补充|调整计划)")
SKIP_SAMPLE = re.compile(r"(?:不|无需|跳过)(?:要|用|必)?(?:看|查|核对|分析|复核|处理)?(?:病理|标本|取材|图块)")
SKIP_UNITS = re.compile(r"(?:不要|不用|无需|不必|跳过|不)(?:检查|核对|做|进行|比较)?(?:单位|换算|标定)")


def requested(key,question,intent):
    # Discretionary probes may compete with finish. Keep explicit checks mandatory.
    if key=="site_trace":
        return "measurements" in intent["requested"] or bool(SITE.search(question))
    if key=="sample_trace":
        return bool(SAMPLE.search(question))
    if key=="slide_trace":
        return bool(re.search("图块|染色|病理",question))
    return True


def sources_for(key,evidence,owners):
    """Each specialist can only read the allowed originals of its own department."""
    groups={}
    tools=("slide",) if key=="slide_trace" else ("document","note")
    for role in DELEGATES[key]:
        rows=[r for r in evidence if owners[r["id"]]==role and r["tool"] in tools
              and not r.get("origin") and not r.get("duplicate_of")]
        if rows:
            groups[role]=rows
    return groups


def dimensions(rows):
    for row in rows:
        if row["tool"] not in ("note","document") or row.get("origin") or row.get("duplicate_of"):
            continue
        for match in case_metrics.DIMENSIONS.finditer(row["text"]):
            yield row["id"],match[0]


def size_note(name,rows):
    # Count occurrences, not lesions. A single target can have several reported sizes.
    hits=list(dimensions(rows))
    if not hits:
        return []
    refs=list(dict.fromkeys(ref for ref,_ in hits))[:4]
    values=[value for ref,value in hits if ref in refs]
    note=name+"尺寸复核　所引片段中有 "+str(len(values))+" 组尺寸记录"
    if len(values)>1:
        note+="，请逐项核对目标"
    return [dict(text=note+"。不同检查的读数不直接作差。",refs=refs)]


def delegate(key,groups,names):
    responses=[]
    for role,rows in groups.items():
        local={r["id"]:role for r in rows}
        answers=quotes(key,rows,local,{role:names[role]})
        for item in answers:
            if not item["refs"] or any(ref not in local for ref in item["refs"]):
                raise ValueError("out-of-scope response")
            if key!="slide_trace" and not item["text"].startswith(names[role]):
                raise ValueError("wrong specialist")
        responses.extend(answers)
    return responses


def review(key,groups,rows,state,names):
    receipts=[]
    for role,originals in groups.items():
        ids={r["id"] for r in originals}
        refs=list(dict.fromkeys(ref for row in rows for ref in row["refs"] if ref in ids))
        status="failed" if state=="failed" else "returned" if refs else "missing"
        message={"failed":"本轮回查未完成","returned":"已返回本科依据","missing":"未找到对应原句"}[status]
        receipts.append(dict(sender="qc",target=role,tool=key,label=LABELS[key],status=status,
                             message=names[role]+" · "+message,refs=refs))
    return receipts


def quotes(key, evidence, owners, names):
    """Read only the relevant role and modality, including below the initial ranking window."""
    if key=="size_context":
        return size_note(next(iter(names.values())),evidence)
    if key == "slide_trace":
        return [dict(text="图块检查范围　"+line,refs=[row["id"]])
                for row in evidence if owners[row["id"]]=="pathology" and row["tool"]=="slide"
                and row["text"].startswith("染色未确认，")
                for line in row["text"].splitlines() if re.match(r"^\d+ 个独立图块，",line)][:1]
    roles = DELEGATES[key]
    pattern = SITE if key=="site_trace" else SAMPLE
    found = []
    for role in roles:
        seen = set()
        for row in evidence:
            if (owners[row["id"]]!=role or row["tool"] not in ("note","document")
                    or row.get("origin") or row.get("duplicate_of")):
                continue
            for clause in re.split(r"[。；;\n]",row["text"]):
                clause=clause.strip()
                if len(seen)>=2 or clause in seen or not pattern.search(clause):
                    continue
                seen.add(clause)
                found.append(dict(text=names[role]+"补查原句　"+clause,refs=[row["id"]]))
            if len(seen)>=2:
                break
    return found


def proposals(question, plan, pairs, results, key, evidence, owners):
    """Return tool names and fixed reasons. No record text is sent to the scheduler."""
    intent=plan["intent"]
    question=re.sub(r"\s+","",question)
    if (not plan["automatic"] or intent["only"] or intent["interval"] or intent["other_interval"]
            or STOP.search(question) or any(p["status"]=="conflict" for p in pairs)):
        return {}
    excluded=set(intent["excluded"])
    gaps=[p for p in pairs if p["status"] in ("unlinked","review") and not p.get("source_review")]
    text_roles={owners[r["id"]] for r in evidence if r["tool"] in ("document","note") and not r.get("origin")}
    steps={}
    rows=results[key]
    if key=="linkage" and gaps and "linkage" not in excluded:
        if ({"radiology","ultrasound"}<=text_roles and "measurements" not in excluded and
                any(set(p["roles"])=={"radiology","ultrasound"} for p in gaps)):
            steps["site_trace"]="放射与超声记录缺少明确关联，分开回查部位，保留不同目标"
        if ("pathology" in text_roles and any("pathology" in p["roles"] for p in gaps)
                and not SKIP_SAMPLE.search(question)):
            steps["sample_trace"]="病理记录未能对应同一目标，核查是否有取材依据"
    if key in ("site_trace","measurements") and results.get("site_trace") and "measurements" not in excluded:
        readings=[r for r in results["site_trace"] if case_metrics.DIMENSIONS.search(r["text"])]
        if readings:
            if "measurements" not in results:
                steps["measurements"]="部位原句含尺寸，先核对已提取的测量记录"
            else:
                known={ref for item in results["measurements"] for ref in item["refs"]}
                if any(not known.intersection(r["refs"]) for r in readings):
                    steps["raw_sizes"]="发现尚未列入测量记录的报告尺寸，保留原句与单位"
    if key=="measurements" and rows and "measurements" not in excluded:
        pixels=any(re.search(r"\d\s*(?:px|像素)",r["text"],re.I) for r in rows)
        if pixels and not SKIP_UNITS.search(question):
            steps["units"]="测量结果含像素读数，先核查能否与物理尺寸比较"
        if not SKIP_SAMPLE.search(question) and any("pathology" in p["roles"] for p in gaps) and any(
                r["tool"]=="slide" and r["text"].startswith("染色未确认，") for r in evidence):
            steps["slide_trace"]="测量目标与图块尚未关联，核对现有检查覆盖范围"
    if key in ("site_trace","measurements","raw_sizes") and "site_trace" in results and "measurements" in results:
        # A site lookup with no match does not invalidate dimensions already quoted
        # from the separate reports. Never treat model output as another report.
        groups=sources_for("size_context",evidence,owners)
        if "measurements" not in excluded and groups:
            observed=[r for k in ("site_trace","measurements","raw_sizes") for r in results.get(k,[])]
            cited={ref for row in observed for ref in row["refs"]}
            if any(ref not in cited for records in groups.values() for ref,_ in dimensions(records)):
                steps.setdefault("raw_sizes","有影像报告的尺寸尚无引用，定向补查原文")
            if sum(1 for records in groups.values() for ref,_ in dimensions(records) if ref in cited)>1:
                steps["size_context"]="发现多组报告读数，分科复核来源，不假设属于同一目标"
    return steps
