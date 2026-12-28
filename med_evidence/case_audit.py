"""Decision points and source checks for a single consultation version."""
import re

from . import case_facts, case_metrics, case_review, case_probes, case_targets


def questions(comparisons, plan, needed, first):
    prompts = []

    def ask(text, roles, refs):
        if text and not any(p["text"]==text for p in prompts):
            prompts.append(dict(text=text,roles=roles,refs=list(dict.fromkeys(refs))))

    for item in comparisons:
        if item["status"]=="match":
            continue
        label = item["title"].removesuffix("待核对")
        prompt = {
            "同源资料":"这些记录来自同一份原件吗？请移除重复项或改用独立原件。",
            "事件状态":"这项操作实际完成了吗？请核实执行状态并提供注明实际日期的原件。",
            "标本时间":"请核对取材和接收的原始登记，两份记录中的实际日期分别是哪天？",
            "侧别":"这些记录描述的是同一目标吗？请对照目标编号核实侧别。",
            "目标号缺少对照":"各目标分别对应哪份原件？请补充带目标编号和位置的记录。",
        }.get(label)
        if item["status"]=="conflict" and not prompt:
            prompt = f"各科的{label}记录有分歧，能否提供对应的原始登记或更正后的报告？"
        ask(prompt,item["roles"],item["refs"])
    if plan["intent"]["interval"] and plan["remaining"] and not prompts:
        ask("能否补充标有同一标本号的实际取材日期和病理接收日期？",["clinical","pathology"],[])
    for row in needed:
        prompt = row["text"].replace("如需对应目标与标本，","")
        ask("能否"+prompt.rstrip("。")+"？",[row["role"]],row["refs"])
    for role,opinion in first.items():
        if opinion["status"]=="missing":
            ask(opinion["text"].split("，")[0]+"，能否补充该科的脱敏原件？",[role],[])
    return prompts


def check(assessment, proof, comparisons, plan, owners=None, sources=None):
    originals = {row["id"]:row for row in proof}
    failures = []
    cited = 0
    index = assessment.get("targets")
    if index is not None:
        if not case_targets.verify(index,proof,owners,sources):
            failures.append("目标描述、日期或差值与原始资料不一致，已暂停导出。")
        cited += len(index["rows"])+len(index["changes"])
        for item in assessment.get("bindings",[]):
            if not verified_binding(item,assessment["binding_options"],originals,owners):
                failures.append("影像区域或目标描述与来源不一致，已暂停导出。")
    if owners is not None:
        for receipt in plan.get("receipts",[]):
            refs=receipt["refs"]
            if ((receipt["status"]=="returned")!=bool(refs) or
                    any(ref not in originals or owners.get(ref)!=receipt["target"] for ref in refs)):
                failures.append("科室回执与证据归属不一致，已暂停导出。")
    for item in comparisons:
        if item["title"]=="同源资料待核对" or (item.get("affects_interval") and plan["intent"]["interval"]):
            failures.append(item["message"])
    for group,rows in (("综合记录",assessment["lines"]),("本次回答",assessment["answer"]["lines"]),
                       ("跨科对照",assessment["fusion"]),("目标关联",assessment.get("bindings",[])),
                       ("读数限制",assessment.get("limits",[])),("两期记录",assessment.get("report_pairs",[]))):
        for i,row in enumerate(rows,1):
            text,refs = row["text"],row["refs"]
            if not refs and not re.search(r"\d|报告记录|摘录　|工具读数|记录相同",text):
                continue
            cited += 1
            inputs = [originals[r] for r in refs if r in originals]
            series = index and any(r["text"]==text and r["refs"]==refs for r in index["changes"])
            if (not refs or len(inputs)!=len(refs)
                    or not (series or ("最大径差值 " not in text and supported(text,inputs)))):
                failures.append(f"{group}第 {i} 条缺少对应原文或读数，已暂停导出。")
    return dict(checked=cited,failures=list(dict.fromkeys(failures)))


def verified_binding(item,options,originals,owners):
    if len(item.get("refs",[]))<2:
        return False
    image,ref = item["refs"][:2]
    if ref not in originals or image not in originals or owners.get(ref)!=owners.get(image):
        return False
    for option in options:
        if (option["image"],option["region"])!=(image,item["region"]):
            continue
        for target in option["targets"]:
            if target["target"]!=item["target"] or [image,*target.get("refs",[target["ref"]])]!=item["refs"]:
                continue
            reading,quote = item.get("reading",""),item.get("quote","")
            return (item["text"]=="人工核对归属 · "+option["label"]+" → "+target["label"]+"。仅记录本次确认，不作为独立佐证。"
                    and reading==option["reading"] and (not reading or reading in originals[image]["text"].splitlines())
                    and quote==target.get("quote","") and quote in originals[ref]["text"])
    return False


def supported(text, sources):
    """Re-read the cited inputs for deterministic claims. Do not infer clinical validity."""
    raw = [r["text"] for r in sources]
    if text.startswith(("超声科尺寸复核　","放射科尺寸复核　")):
        refs=[r["id"] for r in sources]
        return case_probes.size_note(text.split("尺寸复核",1)[0],sources)==[dict(text=text,refs=refs)]
    if text.startswith("图块检查范围　"):
        return (len(sources)==1 and sources[0]["tool"]=="slide" and raw[0].startswith("染色未确认，")
                and text.partition("　")[2] in raw[0].splitlines())
    if re.match(r"^(临床科|病理科|超声科|放射科)补查原句　",text):
        return (len(sources)==1 and sources[0]["tool"] in ("note","document") and not sources[0].get("origin")
                and text.partition("　")[2] in [s.strip() for s in re.split(r"[。；;\n]",raw[0])])
    if text.startswith("染色未确认，仅检查图块"):
        return len(sources)==1 and sources[0]["tool"]=="slide" and raw[0].startswith(text)
    if text.startswith(("手动标尺 · ","DICOM ","NIfTI pixdim · ")):
        return len(sources)==1 and sources[0]["tool"] in ("measure","box_measure") and text in raw[0].splitlines()
    if text.startswith("未标定，仅记录像素。"):
        return len(sources)==1 and sources[0]["tool"] in ("measure","box_measure") and bool(re.search(r"\d\s*px\b",raw[0]))
    if text.startswith(("超声科报告 · ","放射科报告 · ")) and "报告最大径" in text:
        if len(sources)!=2 or sources[0]["tool"]!="previous" or sources[1]["tool"] not in ("note","document"):
            return False
        name = text.split("报告 · ",1)[0]
        role = "ultrasound" if name=="超声科" else "radiology"
        return any(pair["text"]==text for pair in case_metrics.report_trends({role:sources},[],{role:name}))
    if text.startswith("人工核对归属"):
        region = re.search(r"区域 ([1-5]) →",text)
        return (len(sources)>=2 and sources[0]["tool"] not in ("document","note","previous")
                and (not region or re.search(r"^区域 "+region[1]+" · ",raw[0],re.M))
                and sources[1]["tool"] in ("document","note")
                and any(k=="目标号" and re.search(r"→ 目标号 "+re.escape(v)+r"(?= · |。)",text)
                        for k,v in case_review.identifiers(raw[1])))
    if len(raw)==1 and raw[0] in text and text.endswith(raw[0]):
        return True
    if "按日历日期相隔" in text:
        dates, numbers = {}, {}
        for row in sources:
            if row["tool"] not in ("document","note") or row.get("origin"):
                return False
            file = row["id"].split(".")[0]
            for label,value in case_review.identifiers(row["text"]):
                if label=="标本号":
                    numbers.setdefault(file,set()).add(value)
            for name,day,state in case_facts.events(row):
                if state=="已记录":
                    dates.setdefault(file,set()).add((name,day))
        files = dates.keys() & numbers.keys()
        return any(text==case_metrics.specimen_interval((start,end,[]))[0]["text"]
                   for a in files for b in files if a!=b and len(numbers[a])==1 and numbers[a]==numbers[b]
                   for name,start in dates[a] if name in ("采样","取材","采集")
                   for tag,end in dates[b] if tag in ("收样","接收") and start<=end)
    if text.startswith(("按原文日期，","取材 ")) or re.match(r"\d{4}-\d\d-\d\d　",text):
        valid = {day for row in sources for _,day,state in case_facts.events(row) if state=="已记录"}
        if not set(re.findall(r"\d{4}-\d\d-\d\d",text))<=valid:
            return False
    if "报告记录　" in text:
        value = text.split("报告记录　",1)[1].removesuffix("。请核实测量对象。")
        fields,_ = case_review.extract("ultrasound",sources)
        return any(f["label"]=="报告尺寸" and value==(
            ("目标号 "+f["target"]+" · " if f.get("target") else "")+f["value"]) for f in fields)
    if text.startswith("工具读数　"):
        return any(r["tool"] in ("measure","box_measure") and text[5:] in r["text"] for r in sources)
    if "摘录　" in text:
        return any(text.partition("摘录　")[2].rstrip("…") in source for source in raw)
    if re.match(r"(?:区域\s*\d+|所选区域)的",text):
        reading = text.partition("的")[2].partition("。")[0]
        region = text.partition("的")[0]
        return any(reading in line and (region=="所选区域" or line.startswith(region+" · "))
                   for row in sources if row["tool"] in ("measure","box_measure")
                   for line in row["text"].splitlines())
    if "差值 " in text and "本次 " in text:
        labs = case_metrics.clinical(sources)
        return any(line["text"] in text for line in labs["lines"])
    for label,value in case_review.identifiers(text):
        if not any((label,value) in case_review.identifiers(src["text"]) for src in sources
                   if src["tool"] in ("note","document")):
            return False
    if "均记录" in text:
        label = text.partition("记录相同")[0]
        if label in ("目标号","标本号","病例号"):
            identifier = text.split("均记录")[-1].rstrip("。")
            return len({src["id"].split(".")[0] for src in sources
                        if (label,identifier) in case_review.identifiers(src["text"])})>=2
    for value in re.findall(r"(?<![\d.])\d+(?:\.\d+)?\s*(?:px|mm|cm|毫米|厘米|像素)",text,re.I):
        if not any(re.search(r"(?<![\d.])"+re.escape(value)+r"(?![a-zA-Z0-9])",source) for source in raw):
            return False
    return True
