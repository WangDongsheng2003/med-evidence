"""Bounded, read-only case tools. Each result points to the record that supports it."""
from itertools import islice
import re

from . import assistant, case_execution, case_metrics, case_plan, case_probes, vision


TOOLS = {
    **case_probes.DESCRIPTIONS,
    "timeline":"按原件日期排列检查、取材、接收及检验事件",
    "measurements":"核对报告尺寸和工具读数，区分毫米与像素",
    "linkage":"对照标本编号、目标编号和侧别，优先返回分歧",
    "find_text":"查找可用的原文片段，不能替代失败的测量或模型",
    "raw_sizes":"在报告原文中定位带物理单位的尺寸，保留原句和不确定性",
    "units":"核对已取得的单位，判断像素和报告尺寸能否比较",
    "interval":"基于已核对的标本编号与日期计算取材至接收的日历天数",
    "labs":"按问题指定的检验项目回读本次与既往记录，核对日期和单位",
    "clinical_text":"定位临床科检验原句，不能替代检验核对",
    "quality":"回读同科已完成的图像或序列质量检查，不能代替专科推理",
    "finish":"已有足够资料，结束补查并汇总",
}
PREFERRED = {"specimen":"linkage","target":"linkage","history":"timeline",
             "measurement":"measurements","fields":"linkage"}
LABELS = {**case_probes.LABELS,"timeline":"整理时间线","measurements":"核对尺寸和单位","linkage":"对照编号和侧别",
          "interval":"计算取材至接收间隔","units":"核对单位可比性","labs":"对照检验记录",
          "raw_sizes":"定位报告尺寸原句","quality":"回查图像质量记录",
          "clinical_text":"回查临床检验原句","find_text":"回查原文","finish":"结束补查"}
OTHER_INTERVAL = "目前只计算取材至接收的日历天数。请明确起止事件，其他间隔需对照原始记录。"
EMPTY_HINTS = {
    **case_probes.EMPTY,
    "timeline":"未提取到有效日期，请补充带日期的检查或取材记录。",
    "measurements":"未提取到可用尺寸，请核对带单位的原始读数。",
    "linkage":"没有可对照的编号或侧别，请核对资料归属。",
    "find_text":"没有可回查的对应原文，请补充已核实的记录。",
    "raw_sizes":"原文中未找到带单位的尺寸，请核对报告原件。",
    "units":"没有可核对的尺寸单位，不能比较。",
    "interval":"标本号与取材、接收日期未能唯一对应，暂不计算间隔。",
    "labs":"没有匹配的检验记录，请核对项目、日期和单位。",
    "quality":"没有同科可回查的图像质量记录。",
    "clinical_text":"没有匹配的临床检验原句，请核对原件。",
}


def timeline(fields):
    events = sorted((f["value"],role,f["label"][:-2],f["ref"]) for role,f in fields
                    if f["label"].endswith("日期"))
    return [dict(text=f"{day}　{role} · {tag}",refs=[ref]) for day,role,tag,ref in events]


def measurements(fields, evidence):
    rows = [dict(text=role+"报告记录　"+("目标号 "+f["target"]+" · " if f.get("target") else "")+f["value"],refs=[f["ref"]])
            for role,f in fields if f["label"]=="报告尺寸"]
    for row in evidence:
        if row["tool"] in ("measure","box_measure"):
            lines = [s for s in row["text"].splitlines() if re.search(r"px|mm|毫米|像素",s,re.I)]
            numbered = [s for s in lines if re.match(r"区域 [1-5] · ",s)]
            for line in (numbered[:5] or lines[:1]):
                rows.append(dict(text="工具读数　"+line,refs=[row["id"]]))
    return rows


LINK_FIELDS = ("病例号","标本号","侧别","目标号")


def linkage(comparisons):
    return [dict(text=c["title"]+" · "+c["message"],refs=c["refs"],status=c["status"])
            for c in comparisons if c["title"].startswith(LINK_FIELDS)]


def find_text(evidence, names, owners, failures, plan):
    """Search the current case again, including text not selected in round one."""
    affected = {}
    for failure in failures:
        affected.setdefault(failure["role"],set()).add(failure["tool"])
    found = {}
    for row in evidence:
        role = owners[row["id"]]
        if row["tool"] not in ("document","note") or (affected and role not in affected):
            continue
        found.setdefault(role,[]).append(row)
    excerpts = []
    for role,rows in found.items():
        tools = affected.get(role,set())
        if tools.intersection({"measure","box_measure"}):
            topic = "measurement"
        elif tools.intersection({"histology","slide"}):
            topic = "fields"
        else:
            topic = plan["key"]
        rows.sort(key=lambda r:r.get("rank",0))
        item = case_plan.prioritize({"key":topic},rows)[0]
        excerpts.append(dict(text=names[role]+"原文　"+item["text"],refs=[item["id"]]))
    return excerpts


def parameters(question, intent):
    """Compile only supported filters. Clinical dates used for linkage always stay complete."""
    args = {}
    text = re.sub(r"\s+", "", question)
    if "labs" in intent["requested"]:
        tests = list(dict.fromkeys(m["name"].upper() for m in case_metrics.ANALYTE.finditer(question)))
        if tests:
            args["labs"] = {"tests":"、".join(tests)}
    if "timeline" in intent["requested"] and not (intent["interval"] or intent.get("other_interval")):
        order = re.search(r"(最近|最新|最早|从晚到早|倒序|从早到晚)(?:的)?(?:(\d{1,3})条)?",text)
        if order:
            args["timeline"] = {"order":"升序" if order[1] in ("最早","从早到晚") else "降序"}
            if order[2] and int(order[2])>0:
                args["timeline"]["limit"] = min(int(order[2]),12)
    return args


def schedule_tool(question, plan, candidates, feedback):
    """The local model sees only tool names, status, counts and the user task."""
    options = list(candidates)
    selected, = assistant.schedule("会诊任务："+question+"\n重点："+plan["goal"]+
                                   "\n进展："+"、".join(plan.get("signals",()))+
                                   "。根据前一步结果选择一个有用的工具，证据够用时结束。",
                                   options,feedback,descriptions=TOOLS,arguments=plan.get("parameters"))
    if selected not in options:
        raise ValueError
    return selected,"本机模型"


def next_tool(question, plan, candidates, feedback):
    try:
        return schedule_tool(question,plan,candidates,feedback)
    except (vision.Unavailable, ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError, TimeoutError):
        return candidates[0],"规则回退"


def lab_results(labs, tests=""):
    asked = set(tests.split("、")) if tests else set()
    return [r for r in [*labs["lines"], *labs["alerts"]] if r["refs"] and
            (not asked or r["text"].split()[0].upper() in asked)]


def run(question, plan, first, comparisons, evidence, owners, names, failures, emit, guard,
        *, decide=next_tool, labs=None, parallel=False, policy=None, pairs=()):
    """Choose again after every observation. Each read-only capability can run once."""
    intent = plan.get("intent") or case_plan.objectives(question)
    params = parameters(question,intent)
    plan["parameters"] = params
    fields = [(names[role],f) for role,opinion in first.items() for f in opinion.get("fields",[])]
    has_reading = any(r["tool"] in ("measure","box_measure") for r in evidence)
    written = [r for r in evidence if r["tool"] in ("note","document")]
    affected = {f["role"] for f in failures}
    fallback = [r for r in written if not failures or owners[r["id"]] in affected]
    failed_measure = {f["role"] for f in failures if f["tool"] in ("measure","box_measure")}
    size_sources = [r for r in written if owners[r["id"]] in (failed_measure or {"radiology","ultrasound"})]
    quality = [r for r in evidence if owners[r["id"]] in affected and r["tool"] in ("slide","quality")]
    required = set(intent["requested"])
    excluded = set(intent["excluded"])
    available = list(intent["requested"])
    has_link = any(c["title"].startswith(LINK_FIELDS) for c in comparisons)
    if not intent["only"]:
        if has_link:
            available.append("linkage")
        if any(f["label"].endswith("日期") for _,f in fields):
            available.append("timeline")
        if has_reading or any(f["label"]=="报告尺寸" for _,f in fields) or plan["key"]=="measurement":
            available.append("measurements")
        if plan["key"]=="history" and any(f["label"]=="检验记录" for _,f in fields):
            available.append("labs")
    if has_link and any(c["status"]=="conflict" for c in comparisons):
        required.add("linkage")
    preferred = PREFERRED.get(plan["key"])
    if preferred:
        required.add(preferred)
    if has_reading:
        required.add("measurements")
    if (plan.get("automatic") and not intent["only"] and not intent["interval"] and
            not intent["other_interval"] and any(p["status"] in ("review","unlinked") for p in pairs)
            and any(owners[r["id"]] in ("ultrasound","pathology","radiology") for r in written)
            and not case_probes.STOP.search(re.sub(r"\s+","",question))):
        available.append("linkage")
        required.add("linkage")
    ready = [k for k in dict.fromkeys(available) if k not in excluded]
    ready.sort(key=lambda k:(k not in required,k!=preferred))
    trace, sections, feedback = [], [], []
    reasons, done, results = {}, set(), {}
    parents = {}
    plan["signals"] = []
    plan["requested"] = [LABELS[k] for k in intent["requested"]]
    if intent["interval"]:
        plan["requested"].append(LABELS["interval"])
    if intent["units"]:
        plan["requested"].append(LABELS["units"])

    def enqueue(key, why, recovery=False):
        if key in done or key in ready or key in excluded:
            return
        ready.insert(0,key)
        required.add(key)
        reasons[key] = (why, recovery)

    affected_refs = {ref for item in comparisons if item["title"] in ("同源资料待核对","事件状态待核对")
                     for ref in item["refs"]}
    if affected_refs and written and not failures and not intent["only"]:
        enqueue("find_text","出现同源记录或待核事件，回读相关原文并暂停推算",True)
    if failures:
        if quality:
            enqueue("quality","专科推理未完成，改查本科已有图像质量记录",True)
        if fallback and any(f["tool"]!="lab_review" for f in failures):
            enqueue("find_text","工具未完成，回查同科原文",True)
        if any(f["tool"]=="lab_review" for f in failures) and "labs" not in excluded:
            if "labs" in ready:
                ready.remove("labs")
            enqueue("clinical_text","检验解析失败，仅回查临床科原文",True)
    elif not ready and written:
        enqueue("find_text","按资料回读原文")
    dates = None

    def ordered_dates():
        options = params.get("timeline",{})
        rows = timeline(fields)
        if options.get("order")=="降序":
            rows.reverse()
        return rows[:options.get("limit")]

    def review_labs():
        parsed = labs if labs is not None else case_metrics.clinical(
            [r for r in evidence if owners[r["id"]]=="clinical"])
        return lab_results(parsed,**params.get("labs",{}))

    def clinical_text():
        asked = set(params.get("labs",{}).get("tests","").split("、"))-{""}
        rows = []
        for row in written:
            if owners[row["id"]]!="clinical":
                continue
            for clause in re.split(r"[，,。；\n]",row["text"]):
                tests = {m["name"].upper() for m in case_metrics.ANALYTE.finditer(clause)}
                if tests and (not asked or tests<=asked):
                    rows.append(dict(text="临床原句（未核验）　"+clause.strip(),refs=[row["id"]]))
                    if len(rows)==3:
                        return rows
        return rows

    scoped = {}
    plan["receipts"] = []
    actions = {
        **{k:lambda k=k:case_probes.delegate(k,scoped[k],names) for k in case_probes.LABELS},
        "timeline":ordered_dates,
        "measurements":lambda:measurements(fields,evidence),
        "linkage":lambda:linkage(comparisons),
        "find_text":lambda:find_text([r for r in written if r["id"] in affected_refs]
                                    if affected_refs and not failures else evidence,names,owners,failures,plan),
        "raw_sizes":lambda:list(islice(case_metrics.reported_dimensions(
            size_sources, fields if results.get("measurements") else []),4)),
        "labs":review_labs,
        "clinical_text":clinical_text,
        "units":lambda:case_metrics.check_units(results.get("measurements",[])+results.get("raw_sizes",[])),
        "interval":lambda:case_metrics.specimen_interval(dates),
        "quality":lambda:[dict(text=names[owners[r["id"]]]+"已有质量记录　"+r["text"],refs=[r["id"]])
                          for r in quality],
    }
    plan["initial"] = list(ready)
    completed = {}
    batch = 0
    independent = {"timeline","measurements","labs","linkage"}
    for _ in range(len(actions)):
        guard()
        if not ready:
            break
        recoveries = [k for k in ready if reasons.get(k,("",False))[1]]
        options = recoveries or list(ready)
        if any(o.state=="ok" for o in feedback) and not required.intersection(ready):
            options.append("finish")
        # Select among applicable fallbacks only. They do not grant fresh image operations.
        if completed:
            # Consume every observation from the previous batch before replanning.
            key,via = next(iter(completed)),"并行必查"
        elif len(options)==1:
            key=options[0]
            via="重新规划" if recoveries else "按结果追加" if key in parents else "按资料选择"
        else:
            try:
                key,via = decide(question,plan,list(options),list(feedback))
                if key not in options:
                    raise ValueError
            except (vision.Unavailable, ValueError, KeyError, TypeError, IndexError, TimeoutError):
                key,via = options[0],"规则回退"
        guard()
        if key=="finish":
            skipped=[LABELS[k] for k in ready if k in parents]
            trace.append(dict(key=key,label=LABELS[key],via=via,state="完成",count=0,
                              reason="必查项已处理，结束可选核对"+("，未执行"+"、".join(skipped) if skipped else ""),
                              candidates=options,skipped=skipped))
            break
        reason, recovery = reasons.get(key,("",False))
        if recovery:
            if via!="重新规划":
                via = "重新规划 · "+via
            emit(dict(stage="重新规划 · "+reason,role="qc",replan=True))
        if not completed:
            group = [key]
            if parallel and key in independent and key in required and not recovery:
                group.extend(k for k in options if k!=key and k in required and k in independent)
            if len(group)>1:
                batch += 1
            group_options = options
            emit(dict(stage=("并行核对 · " if len(group)>1 else "")+"、".join(LABELS[k] for k in group),role="qc"))
            if key in case_probes.LABELS:
                scoped[key]=case_probes.sources_for(key,evidence,owners)
                for role in scoped[key]:
                    emit(dict(stage=LABELS[key],role=role,sender="qc",state="request"))
                guard()
            completed = case_execution.execute(group,actions,owners,guard,policy,LABELS)
        ready.remove(key)
        done.add(key)
        rows,state,ms = completed.pop(key)
        guard()
        feedback.append(assistant.Observation(name=key,state=state,count=len(rows)))
        results[key] = rows
        if key in scoped:
            receipts=case_probes.review(key,scoped[key],rows,state,names)
            for receipt in receipts:
                emit(dict(stage=receipt["message"],role=receipt["target"],sender="qc",state="reply"))
                plan["signals"].append(receipt["message"])
            plan["receipts"].extend(receipts)
        hint = (EMPTY_HINTS[key] if state=="empty" else
                LABELS[key]+"失败，请人工核对原件。" if state=="failed" else "")
        if key=="linkage" and state=="empty" and any(f["label"] in LINK_FIELDS for _,f in fields):
            hint = "已有原文记录，缺少独立对照，暂不能确认资料归属。"
        if rows:
            sections.append(dict(key=key,rows=rows))
        before = set(ready)
        if key=="measurements":
            pixels = any(re.search(r"\d\s*(?:px|像素)",r["text"],re.I) for r in rows)
            if pixels:
                plan["signals"].append("有像素读数")
            if (not rows or (intent["units"] and not any("报告记录" in r["text"] for r in rows))) and size_sources:
                enqueue("raw_sizes","缺少结构化报告尺寸，改查影像科室的原始尺寸语句",True)
        if key in ("measurements","raw_sizes") and "raw_sizes" not in ready and intent["units"]:
            if results.get("measurements") or results.get("raw_sizes"):
                enqueue("units","已取得带单位的读数，核查能否比较")
        if key in ("linkage","timeline") and intent["interval"] and {"timeline","linkage"} <= done:
            dates = case_metrics.linked_dates(comparisons,results["timeline"],results["linkage"],first)
            if dates:
                enqueue("interval","标本编号和两端日期均已对应，计算日历天数")
            elif fallback:
                enqueue("find_text","编号和日期无法唯一对应，暂停计算并回查原文",True)
        if key=="linkage" and any(row["status"]=="conflict" for row in rows):
            plan["signals"].append("编号或侧别有分歧")
        if not failures and state!="failed" and plan.get("automatic"):
            probes=case_probes.proposals(question,plan,pairs,results,key,evidence,owners)
            for extra,why in probes.items():
                if extra not in done and extra not in ready and extra not in excluded:
                    enqueue(extra,why)
                    if not case_probes.requested(extra,question,intent):
                        required.discard(extra)
                    plan["signals"].append(why)
        if state!="ok" and fallback and key in ("timeline","linkage","interval") and not (
                key=="linkage" and set(ready).intersection(case_probes.LABELS)):
            enqueue("find_text",LABELS[key]+"未取得有效结果，回查原文",True)
        if state=="failed" and key=="labs" and any(owners[r["id"]]=="clinical" for r in written):
            enqueue("clinical_text","检验核对失败，仅回查临床科原文",True)
        added = [k for k in ready if k not in before]
        for extra in added:
            parents[extra]=key
        trace.append(dict(key=key,label=LABELS[key],via=via,state=assistant.TITLES[state],
                          count=len(rows),reason=reason,hint=hint,candidates=group_options,
                          ms=ms,batch=batch if len(group)>1 else None,arguments=params.get(key,{}),
                          reused=key=="labs" and labs is not None,
                          **({"after":LABELS[parents[key]]} if key in parents else {}),
                          added=[LABELS[k] for k in added],
                          refs=list(dict.fromkeys(ref for r in rows for ref in r["refs"]))[:6]))
        if added:
            plan["signals"].append("追加"+"、".join(LABELS[k] for k in added))
            emit(dict(stage=LABELS[key]+"后追加"+"、".join(LABELS[k] for k in added),role="qc",replan=True))
    guard()
    plan["remaining"] = [LABELS[k] for k,wanted in (("interval",intent["interval"]),("units",intent["units"]))
                         if wanted and k not in done]
    return sections,trace

def synthesize(names, actual, first, comparisons, readings, sections, plan, flags, followups, evidence):
    """Compose the report from selected, cited claims; never ask a model to supply numbers."""
    conflicts = [c for c in comparisons if c["status"]=="conflict"]
    lines = []
    def add(text,refs=()):
        lines.append(dict(text=text,refs=list(dict.fromkeys(refs))))

    if plan["failures"] or any(a["state"]=="失败" for a in plan["actions"]):
        add("以下为部分结果。未完成的工具不能作为阴性或排除依据。")
    if conflicts:
        for c in conflicts:
            add(c["message"],c["refs"])
    elif len(actual)<2:
        add("目前缺少跨科对照资料，不能据此完成独立交叉核对。")
    else:
        links = next((s["rows"] for s in sections if s["key"]=="linkage"),[])
        for link in links:
            if link["status"]=="match":
                add(link["text"],link["refs"])
        if not any(c["status"]=="match" for c in comparisons):
            add("各科未提取到可直接对应的共同字段，请先核对资料归属。")
        if not any(s["key"]=="timeline" for s in sections):
            for c in comparisons:
                if c["title"]=="标本时间顺序":
                    add(c["message"],c["refs"])

    for r in readings:
        add(assistant.TOOLS[r["tool"]]+"　"+r["text"],[r["ref"]])
    # Keep the exact clause once when two different tools return the same evidence.
    raw={(r["text"].partition("　")[2],tuple(r["refs"])) for s in sections if s["key"]=="raw_sizes"
         for r in s["rows"]}
    for section in sections:
        if section["key"]=="linkage":
            continue
        if section["key"]=="timeline" and conflicts:
            add("日期按来源列出，冲突解决前不可推断为同一目标的连续事件。")
        for row in section["rows"]:
            if section["key"]=="site_trace" and (row["text"].partition("　")[2],tuple(row["refs"])) in raw:
                continue
            add(row["text"],row["refs"])
    by_id = {r["id"]:r for r in evidence}
    quoted = {ref for s in sections if s["key"]=="find_text" for row in s["rows"] for ref in row["refs"]}
    for role in actual:
        opinion = first[role]
        fields = [f for f in opinion["fields"] if f["label"] in {
            "病史与主诉","检验记录","影像所见","超声记录","报告原文","镜下与染色"}]
        if fields and fields[0]["ref"] not in quoted:
            add(names[role]+"摘录　"+fields[0]["value"],[fields[0]["ref"]])
        for ref in opinion["refs"]:
            row = by_id[ref]
            if row["tool"]=="vision":
                add(names[role]+"模型观察（待核）　"+row["text"],[ref])
        if not any(set(line["refs"]).intersection(opinion["refs"]) for line in lines):
            ref = opinion["refs"][0]
            add(names[role]+"记录　"+by_id[ref]["text"],[ref])
    steps = [names[k]+" · "+item["action"] for k in names for item in followups[k]]
    steps.extend(a["hint"] for a in plan["actions"] if a.get("hint"))
    if any("仅记录像素" in f for f in flags):
        steps.append("未标定的像素读数不可与报告毫米值作差。")
    if any(v["status"]=="pending" for v in first.values()):
        steps.append("有资料的相关性待核，请对照原文确认。")
    return dict(lines=lines,actions=list(dict.fromkeys(steps)))


def render(report):
    lines = ["综合报告"]
    if report.get("coverage"):
        lines.append("资料范围　"+"　".join(item["text"]+" "+" ".join("["+ref+"]" for ref in item["refs"])
                                      for item in report["coverage"]))
    for item in report.get("limits",[]):
        lines.append("读数限制　"+item["text"]+" "+" ".join("["+ref+"]" for ref in item["refs"]))
    for row in report.get("answer",{}).get("lines",[]):
        lines.append(row["text"]+" "+" ".join("["+ref+"]" for ref in row["refs"]))
    if report.get("fusion"):
        lines.append("多模态证据核验")
        for pair in report["fusion"]:
            lines.append(pair["text"]+" "+" ".join("["+ref+"]" for ref in pair["refs"]))
    for item in report.get("bindings",[]):
        lines.append(item["text"]+" "+" ".join("["+ref+"]" for ref in item["refs"]))
    targets = report.get("targets",{})
    if targets.get("rows"):
        lines.append("按目标核对原文")
        for item in [*targets["rows"],*targets["changes"]]:
            if not any(row["text"]==item["text"] and row["refs"]==item["refs"] for row in report["answer"]["lines"]):
                lines.append(item["text"]+" "+" ".join("["+ref+"]" for ref in item["refs"]))
    for item in report.get("display_lines",report["lines"]):
        refs = " ".join("["+ref+"]" for ref in item["refs"])
        lines.append((item["text"]+" "+refs).rstrip())
    if report["actions"]:
        lines.extend(["后续核对",*report["actions"]])
    if report.get("questions"):
        lines.extend(["请确认",*(item["text"] for item in report["questions"])])
    return "\n".join(lines)
