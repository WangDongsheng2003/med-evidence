"""Source-bound notes exchanged by the local specialties during case review."""
import re

from . import case_facts, report_tools
from .case_facts import DATES


FIELDS = {
    "clinical": (
        ("病史与主诉", r"主诉|现病史|既往史|病史|症状|自述|诉有|因.{1,36}(?:就诊|入院|来诊)|体检发现"),
        ("检验记录", r"检验|化验|实验室|(?:TSH|FT[34]|HbA1c|WBC|CRP|ALT|AST)\s*[:：= ]*\d"),
        ("送检记录", r"送检|取材|穿刺"),
    ),
    "radiology": (
        ("检查与部位", r"检查部位|扫描范围|平扫|增强|CT|MRI|X线|胸片"),
        ("影像所见", r"所见|印象|影像提示|影像结论|密度影|信号影|磨玻璃|见.{0,24}(?:结节|占位|肿块)"),
    ),
    "ultrasound": (
        ("超声记录", r"超声|声像|回声|探头|血流|纵横比|径线|探及|彩超|CDFI|结节|液性暗区"),
        ("取材记录", r"引导|穿刺|取材"),
    ),
    "pathology": (
        ("标本与取材", r"标本|取材|穿刺|活检|切除|送检"),
        ("镜下与染色", r"镜下|免疫组化|染色|切片|显微镜|可见.{0,18}(?:细胞|组织)|镜检"),
        ("报告原文", r"病理诊断|病理结果|病理结论|诊断意见"),
    ),
}
IDENTITY = re.compile(
    r"(标本|目标|病灶|结节|病例)(?:编号|号|ID)\s*[:：=为]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9_-]{0,31})(?![A-Za-z0-9_./-])", re.I)
SIDES = re.compile(r"[左右](?=侧|叶|乳|肺|肾|颈|腺叶)")
ID_FIELDS = ("病例号","标本号","目标号","侧别")
# Accept only explicit, delimited structured fields. Incidental mentions of
# organs in a history or an imaging description are not target assignments.
ORGAN = re.compile(r"(?:目标|病灶)器官\s*[:：=]\s*(甲状腺|乳腺|肝|肺|肾|胰腺|前列腺|子宫|卵巢)(?=[，,；;。\s]|$)")
REQUESTS = {
    "病例号": "请确认这些资料属于同一个脱敏病例。",
    "标本号": "请对照送检单与病理登记，核实标本编号。",
    "目标号": "请对照原报告，核实各科编号是否指向同一个目标。",
    "侧别": "请核对是否为同一部位、同一目标。",
}


def identifiers(text):
    """Skip placeholders, negations and tentative identifiers in the same clause."""
    for clause in re.split(r"[。；;\n]",text):
        if re.search(r"取材|送检|穿刺|采样|接收|收样", clause) and case_facts.status(clause)!="已记录":
            continue
        for match in IDENTITY.finditer(clause):
            if match[2].lower() in {"none","null","unknown","na","nil","pending","tbd","-"}:
                continue
            prefix = clause[:match.start()].rstrip()
            suffix = clause[match.end():].lstrip()
            if re.search(r"(?:并非|非|不是|否认|疑似|可能|排除|未确认|错误的?)$",prefix):
                continue
            if re.match(r"(?:待核|待确认|存疑|有误|错误|不符|[?？])",suffix):
                continue
            yield ("目标号" if match[1] in {"目标","病灶","结节"} else match[1]+"号"),match[2]


def split_line(line):
    """Avoid turning a truncated identifier at the model window into a new ID."""
    pos = 0
    while pos < len(line):
        end = pos + 200
        if end < len(line):
            for pattern in (IDENTITY, DATES, re.compile(r"[左右](?:侧|叶|乳|肺|肾|颈|腺叶)")):
                for hit in pattern.finditer(line, pos, min(len(line),end+64)):
                    if pos < hit.start() < end < hit.end():
                        end = hit.start()
                        break
        fragment = line[pos:end].strip()
        if fragment:
            yield fragment
        pos = end


def extract(role, rows):
    """Read only this role's text. Never infer identifiers from generated observations."""
    anchors, notes, seen = [], [], set()
    counts = {}
    clipped = False

    def put(key, value, anchor=False, target=""):
        nonlocal clipped
        if (key, value, target) in seen:
            return
        limit = 3 if anchor else 2
        if counts.get(key, 0) >= limit:
            clipped = True
            return
        seen.add((key, value, target))
        counts[key] = counts.get(key, 0) + 1
        field = dict(label=key, value=value, ref=row["id"])
        if target:
            field["target"] = target
        (anchors if anchor else notes).append(field)

    for row in rows:
        if row["tool"] not in ("document", "note") or row.get("duplicate_of"):
            continue
        text = row["text"]
        for label, value in identifiers(text):
            put(label,value,True)
        for name,day,state in case_facts.events(row):
            if state=="日期无效":
                put("日期待核",day)
            elif state!="已记录":
                put("事件待核",f"{name} {day}（{state}）",True)
            else:
                put(name+"日期",day,True)
        for clause in re.split(r"[。；;\n]", text):
            clause = clause.strip()
            if not clause:
                continue
            if not DATES.search(clause) and case_facts.status(clause) in ("取消","未完成"):
                for name in re.findall("取材|送检|接收|收样|采样|采集|穿刺",clause):
                    put("事件待核",name+"（"+case_facts.status(clause)+"）",True)
            for key, pattern in FIELDS[role]:
                if re.search(pattern, clause, re.I):
                    put(key, clause if len(clause)<=84 else clause[:83]+"…")
                    break
            for site in case_facts.active_sites(clause):
                targets = [v for k,v in identifiers(site) if k=="目标号"]
                target = targets[0] if len(targets)==1 else ""
                for organ in ORGAN.finditer(site):
                    put("目标器官",organ[1],True,target)
                for side in SIDES.finditer(site):
                    put("侧别",side[0]+"侧",True,target)
                if role!="ultrasound" or "甲状腺" not in clause or len(site)>200:
                    continue
                for item in report_tools.extract_nodules(site)["rows"]:
                    if item["dimensions_mm"] and not item["warnings"]:
                        size = " × ".join(f"{n:g}" for n in item["dimensions_mm"])
                        put("报告尺寸", (item["site"]+item["level"]+" "+size+" mm").strip(),target=target)
    # Bound the text distributed to the other roles even for a long PDF.
    anchors.sort(key=lambda a:a["label"] not in ID_FIELDS)
    fields = anchors[:12] + notes[:6]
    return fields, clipped or len(anchors)>12 or len(notes)>6


def cross_check(records, names):
    """Compare only explicit facts in the delivered first-round records."""
    findings = []

    def entries(*keys):
        return [(k, item) for k in names if k in records
                for item in records[k].get("fields", ()) if item["label"] in keys]

    def add(status, title, message, items):
        findings.append(dict(status=status,title=title,message=message,
                             roles=list(dict.fromkeys(k for k,_ in items)),
                             refs=list(dict.fromkeys(i["ref"] for _,i in items))))

    def describe(items):
        return "、".join(names[k]+"提及"+i["value"] for k,i in items)

    origins = {}
    for role in names:
        for src in records.get(role,{}).get("shared",[]):
            origins.setdefault(src["origin"],[]).append((role,src))
    for copies in origins.values():
        add("review","同源资料待核对","重复原文或同一图像仅计一次，不能互相佐证。请移除重复项或提供独立原件。",copies)
    uncertain = entries("事件待核")
    if uncertain:
        add("review","事件状态待核对",describe(uncertain)+"。未将待核事件计入时间线，请核实实际完成记录。",uncertain)
        findings[-1]["affects_interval"] = any(i["value"].startswith(
            ("取材","采集","采样","接收","收样")) for _,i in uncertain)
    pairs = {}
    target_items = entries("目标号")
    # Only group explicitly named targets. Do not pair lists by position.
    multiple = len(target_items)>len({k for k,_ in target_items})
    if multiple:
        target_ids = sorted({i["value"] for _,i in target_items})
        for value in target_ids:
            group = [(k,i) for k,i in target_items if i["value"]==value]
            if len(group)>1:
                add("match","目标号记录相同",describe(group)+"。",group)
            elif len({k for k,_ in target_items})>1:
                add("review","目标号缺少对照",describe(group)+"，其他原文未找到同号目标。",group)
            for label in ("侧别","目标器官"):
                facts = [(k,i) for k,i in entries(label) if i.get("target")==value]
                if len(facts)<2:
                    continue
                mismatch = len({i["value"] for _,i in facts})>1
                add("conflict" if mismatch else "match",label+("待核对" if mismatch else "记录相同"),
                    "目标号 "+value+" · "+describe(facts)+"。",facts)
        unknown = [(k,i) for k,i in entries("侧别","目标器官") if not i.get("target")]
        if unknown:
            add("review","目标号缺少对照","有多个目标，部分位置没有明确编号，请逐项确认。",unknown)
        if len({k for k,_ in target_items})>1 and not any(
                c["title"]=="目标号记录相同" for c in findings):
            add("conflict","目标号待核对",describe(target_items)+"。"+REQUESTS["目标号"],target_items)
    for key in ID_FIELDS:
        if multiple and key in ("侧别","目标号"):
            continue
        items = entries(key)
        if not items:
            continue
        owners = {k for k,_ in items}
        unique = {i["value"] for _,i in items}
        if len(items)>len(owners):
            add("conflict", key+"待核对", "同科存在多个"+key+"，请按目标分开核对。"+describe(items), items)
        elif len(unique)>1:
            add("conflict",key+"待核对",describe(items)+"。"+REQUESTS[key],items)
        elif len(owners)>1:
            pairs[key] = items
            add("match",key+"记录相同","、".join(names[k] for k,_ in items)+"均记录"+items[0][1]["value"]+"。",items)
        elif key=="标本号" and "pathology" in records:
            add("review","标本号缺少对照",describe(items)+"。请对照送检单和病理登记。",items)

    # Compare the explicit organ field only for a shared target in the
    # same source excerpt. Do not join labels from different reports.
    targets = pairs.get("目标号",[])
    owners = {(k,i["ref"]) for k,i in targets}
    organs = [(k,i) for k,i in entries("目标器官") if (k,i["ref"]) in owners]
    if len({k for k,_ in organs})>1:
        if len({i["value"] for _,i in organs})>1:
            add("conflict","目标器官待核对","同一目标号对应不同器官。"+describe(organs)+"。请逐份核对原始报告。",organs)
        else:
            add("match","目标器官记录相同",describe(organs)+"。",organs)
    specimen = pairs.get("标本号",[])
    owners = {k for k,_ in specimen}
    if "pathology" in owners and not origins and not any(c.get("affects_interval") for c in findings):
        samples = [(k,i) for k,i in entries("取材日期","采样日期","采集日期") if k in owners and k!="pathology"]
        receipts = [(k,i) for k,i in entries("接收日期","收样日期") if k=="pathology"]
        if samples and receipts:
            items = specimen + samples + receipts
            # A separate note may describe a different specimen from the uploaded report.
            files = {k:i["ref"].split(".")[0] for k,i in specimen}
            if any(i["ref"].split(".")[0]!=files[k] for k,i in samples+receipts):
                add("review","标本与日期需对应","标本号与日期来自不同资料，请核实是否对应。",items)
            elif any(len({i["value"] for _,i in group})>1 for group in (samples,receipts)):
                add("review","存在多条日期","请按标本逐条核实取材和接收日期。",items)
            else:
                start,end = samples[0][1]["value"], receipts[0][1]["value"]
                if start>end:
                    add("conflict","标本时间待核对",f"取材 {start} 晚于病理接收 {end}，请核对原始登记。",items)
                else:
                    add("match","标本时间顺序",f"取材 {start}，病理接收 {end}。",items)
    if "pathology" in records and records["pathology"]["refs"]:
        path_fields = records["pathology"].get("fields", ())
        if not any(i["label"] in {"标本与取材","标本号"} for i in path_fields):
            add("review","病理科需补充标本信息","请补充取材部位或标本号，局部图像不能确认来源。",
                [("pathology", {"ref":records["pathology"]["refs"][0]})])
    return sorted(findings, key=lambda i: ("conflict","review","match").index(i["status"]))


def describe_check(item):
    refs = " ".join("["+ref+"]" for ref in item["refs"])
    return item["title"]+" · "+item["message"]+" "+refs


def follow_up(role, comparisons):
    """Route discrepancies back to the owners, without proposing replacement values."""
    tasks = []
    for item in comparisons:
        if item["status"]=="match" or role not in item["roles"]:
            continue
        title = item["title"]
        if "病例号" in title:
            action = "确认原始资料是否属于同一脱敏病例"
        elif "同源" in title:
            action = "请提供独立原件或移除同源资料"
        elif "事件状态" in title:
            action = "请核对实际完成状态与日期"
        elif "标本时间" in title or "日期" in title:
            action = "核对病理接收登记日期" if role=="pathology" else "核对取材记录日期"
        elif "标本号" in title:
            action = "核对病理登记的标本编号" if role=="pathology" else "核对送检单的标本编号"
        elif "目标号" in title:
            action = "对照原报告与图像标记，核实目标编号"
        elif "目标器官" in title:
            action = "对照原报告中的目标号与目标器官"
        elif "侧别" in title:
            action = "核对原件中的部位、侧别与目标"
        else:
            action = "补充取材部位或标本号"
        tasks.append(dict(action=action,refs=item["refs"]))
    return tasks
