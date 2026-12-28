"""Pairwise checks on current, attributed evidence. Never infer an image diagnosis."""
from itertools import combinations
import re

from .case_review import identifiers


REQUEST = {
    "ultrasound": "核对超声原图标记、侧别与目标号",
    "radiology": "核对检查部位、序列及目标号",
    "clinical": "核对病历中的目标号与送检记录",
    "pathology": "核对取材部位、标本号及病理登记",
}
IMAGE = {"measure", "box_measure", "slide", "histology", "vision", "cxr", "anatomy", "lung", "mri"}
LABEL = {"conflict":"有分歧", "review":"待复核", "unlinked":"仅并列", "direct":"编号对应", "bridge":"经取材记录关联"}


def binding_options(first, proof, names, index=None):
    """Only offer explicit, same-specialty target numbers from the current originals."""
    by_id = {row["id"]:row for row in proof}
    result = []
    for role,opinion in first.items():
        if opinion["status"]!="evidence" or opinion.get("shared") or (index and index["clipped"]):
            continue
        fields = opinion.get("fields",[])
        targets = []
        observations = [r for r in (index or {}).get("rows",[]) if r["role"]==role
                        and not r["prior"] and r["target"]]
        described = {r["target"] for r in observations}
        for row in observations:
            # Never select one of several examinations on a user's behalf.
            if (row["uncertain"] or sum(r["target"]==row["target"] for r in observations)!=1
                    or not row["side"] or not row["organ"]):
                continue
            targets.append(dict(target=row["target"],ref=row["ref"],refs=row["refs"],
                                label="目标号 "+row["target"]+" · "+row["organ"]+row["side"]+row["level"]+
                                      " · "+" × ".join(row["mm"])+" mm",quote=row["quote"],day=row["day"]))
        for field in fields:
            if field["label"]!="目标号" or field["value"] in described or opinion.get("clipped"):
                continue
            target,ref = field["value"],field["ref"]
            if sum(1 for r in proof if r["tool"] in ("note","document") and
                   r["id"] in opinion["refs"] and ("目标号",target) in identifiers(r["text"]))>1:
                continue
            site = [f["value"] for f in fields if f.get("target")==target and f["ref"]==ref
                    and f["label"] in ("侧别","目标器官","报告尺寸")]
            targets.append(dict(target=target,ref=ref,label=" · ".join(["目标号 "+target,*site])))
        if not targets:
            continue
        for ref in opinion["refs"]:
            row = by_id[ref]
            if row["tool"] not in ("box_measure","measure","vision","slide","cxr","histology","lung","mri","anatomy"):
                continue
            if row["text"].startswith("既往　"):
                continue
            regions = re.findall(r"^区域 ([1-5]) · ",row["text"],re.M) if row["tool"]=="measure" else []
            for region in dict.fromkeys(regions or [""]):
                label = names[role]+("区域 "+region if region else "影像记录")
                reading = next((line for line in row["text"].splitlines()
                                if region and line.startswith("区域 "+region+" · ")),"")
                result.append(dict(role=role,image=ref,region=region,label=label,targets=targets,reading=reading))
    return result


def bind(options, revision):
    """Translate confirmed choices by the immutable image references of the last snapshot."""
    if not revision or not revision.get("confirmed_links"):
        return []
    images = {link["previous_ref"]:link["ref"] for link in revision["links"]}
    rows = []
    for choice in revision["confirmed_links"]:
        image = images.get(choice["image"])
        for option in options:
            if option["image"]!=image or option["region"]!=choice["region"]:
                continue
            target = next((t for t in option["targets"] if t["target"]==choice["target"]),None)
            if target and (not choice.get("source") or choice["source"]==target["ref"]):
                rows.append(dict(text="人工核对归属 · "+option["label"]+" → "+target["label"]+
                                 "。仅记录本次确认，不作为独立佐证。",refs=[image,*target.get("refs",[target["ref"]])],
                                 target=target["target"],region=choice["region"],reading=option["reading"],
                                 quote=target.get("quote","")))
    return rows


def _bridge(target, specimen, sources, roles):
    """A single third-party clause must connect both IDs. No transitive guesses."""
    for role in roles:
        for row in sources[role]:
            if row["tool"] not in ("note","document") or row.get("origin") or row.get("uncertain"):
                continue
            for clause in re.split(r"[。；;\n]",row["text"]):
                if not re.search("取材|送检|穿刺",clause) or re.search(
                        r"未|不|否|疑|待|无|可能|错误|[?？]",clause):
                    continue
                ids = [(k,v) for k,v in identifiers(clause) if k!="病例号"]
                if len(ids)==2 and set(ids)=={("目标号",target),("标本号",specimen)}:
                    return role,row["id"]
    return None


def _observation(role, refs, rows, names):
    """Keep the unit and only quote what a tool actually returned."""
    for ref in refs:
        row = rows[ref]
        if row["tool"] in ("measure","box_measure"):
            values = re.findall(r"(?:中心长短径|中心径|长短径)\s*\d+(?:\.\d+)?\s*[×xX]\s*\d+(?:\.\d+)?\s*(?:px|mm|毫米|像素)",row["text"])
            if values:
                return names[role]+"候选区域"+"、".join(values[:5])
        elif row["tool"]=="histology":
            match = re.search(r"抽取 \d+ 个视野",row["text"])
            if match:
                return names[role]+match[0]+"用于图像对照"
    return ""


def compare(first, sources, names, findings):
    active = [k for k in names if first[k]["refs"]]
    rows = {r["id"]:r for k in active for r in sources[k]}
    images = {k:[ref for ref in first[k]["refs"] if rows[ref]["tool"] in IMAGE
                 and not rows[ref]["text"].startswith("既往　")] for k in active}
    fields = {k:{f["label"]:f for f in first[k]["fields"] if f["label"] in ("目标号","标本号","侧别")}
              for k in active}
    pairs = []
    for left,right in combinations(active,2):
        roles = [left,right]
        refs = []
        for k in roles:
            refs.extend(f["ref"] for f in fields[k].values())
            refs.extend(images[k] or first[k]["refs"][:1])
        conflicts = [x for x in findings if x["status"]=="conflict" and set(roles).intersection(x["roles"])]
        common = []
        multiple = False
        for key in ("目标号","标本号"):
            groups = [{f["value"]:f["ref"] for f in first[k]["fields"] if f["label"]==key} for k in roles]
            multiple |= any(len(group)>1 for group in groups)
            for value in sorted(groups[0].keys() & groups[1].keys()):
                common.append(key+" "+value)
                refs.extend(g[value] for g in groups)
        shared = [x for x in findings if x["title"]=="同源资料待核对" and set(roles).intersection(x["roles"])]
        unclear = [x for x in findings if x["title"] in ("事件状态待核对","目标号缺少对照")
                   and set(roles).intersection(x["roles"])]
        via = None
        if not common and not multiple and not any(x["status"]=="conflict" for x in findings):
            for a,b in ((left,right),(right,left)):
                if "目标号" in fields[a] and "标本号" in fields[b]:
                    via = _bridge(fields[a]["目标号"]["value"],fields[b]["标本号"]["value"],
                                  sources,[k for k in active if k not in roles])
                    if via:
                        refs.append(via[1])
                        break
        if conflicts:
            status = "conflict"
            reason = "涉及"+"、".join(c["title"] for c in conflicts)+"，暂停关联。"
            refs.extend(ref for c in conflicts for ref in c["refs"])
            action = "先核对冲突原件，再补充会诊。"
        elif shared or (unclear and (common or via)):
            status = "review"
            reason = "同源资料无法独立佐证。" if shared else "事件状态或目标归属不完整，暂停自动关联。"
            action = (shared or unclear)[0]["message"]
            refs.extend(ref for item in shared+unclear for ref in item["refs"])
        elif any(first[k]["status"]=="pending" or first[k].get("clipped") for k in roles+([via[0]] if via else [])):
            status,reason = "review","原文相关性待核或字段未完整提取，不能自动关联。"
            action = "请核对完整原件及目标编号。"
        elif common or via:
            status = "direct" if common else "bridge"
            reason = ("原文均记录"+"、".join(common)+"。"
                      if common else names[via[0]]+"的同一条取材记录列出了两端的目标号和标本号。")
            action = "请核实是否属于同一病例和目标，编号不能证明影像或结论一致。"
        else:
            status = "unlinked"
            reason = "未找到可核实两份资料归属的共同编号或取材记录。"
            if all("侧别" in fields[k] for k in roles):
                reason = "仅侧别相同，无法确认同一目标。"
            action = ("请补充同时注明目标号和标本号的脱敏取材或送检记录。"
                      if "pathology" in roles else "请补充带同一目标号和检查部位的脱敏原报告。")
        limits = []
        tools = [rows[r] for k in roles for r in images[k]]
        if tools and status in ("direct","bridge"):
            limits.append("编号关联只涉及文字记录，影像归属需另行核实")
        if any(r["tool"] in ("measure","box_measure") and re.search("px|像素",r["text"]) for r in tools):
            limits.append("像素读数不能与报告毫米值直接比较")
        if any(r["tool"]=="histology" for r in tools):
            limits.append("视野相似度仅用于查找局部图块，不能判断良恶性")
        elif any(r["tool"]=="slide" for r in tools):
            limits.append("局部图像检查不能代替病理报告")
        observations = [_observation(k,images[k],rows,names) for k in roles]
        reason = "".join(value+"。" for value in observations if value)+reason
        pair = names[left]+" ↔ "+names[right]
        text = f'{pair} · {LABEL[status]}　{reason}{action}'
        if limits:
            text += "。".join(limits)+"。"
        pairs.append(dict(roles=roles,status=status,label=LABEL[status],text=text,reason=reason,action=action,
                          source_review=bool(shared or unclear),limits=limits,refs=list(dict.fromkeys(refs)),
                          images=any(images[k] for k in roles)))
    return sorted(pairs,key=lambda p:list(LABEL).index(p["status"]))


def needed(pairs, first):
    """Condense pair-level gaps into a checklist. Never suggest a replacement ID."""
    needs = {}

    def ask(role, text, refs):
        row = needs.setdefault(role, dict(role=role, text=text, refs=[]))
        row["refs"] = list(dict.fromkeys([*row["refs"], *refs]))[:3]

    for pair in pairs:
        if pair["status"] not in ("unlinked", "review"):
            continue
        roles = pair["roles"]
        if pair["status"] == "review":
            if pair.get("source_review"):
                continue
            for role in roles:
                if first[role]["status"] == "pending" or first[role].get("clipped"):
                    ask(role, "核实原文是否完整、是否与本次问题相关。", first[role]["refs"])
            if not any(k in needs for k in roles):
                ask("clinical", "回查取材或送检记录的完整原文。", pair["refs"])
            continue
        for role in roles:
            fields = {item["label"] for item in first[role]["fields"]}
            if role == "pathology" and not fields.intersection({"标本号", "目标号"}):
                ask(role, "补充注明标本号和取材部位的病理登记或报告。", first[role]["refs"])
            elif role in ("ultrasound", "radiology") and "目标号" not in fields:
                ask(role, "补充注明目标号和检查部位的原始报告。", first[role]["refs"])
        if "pathology" in roles:
            ask("clinical", "如需对应目标与标本，补充在同一条记录中列出两种编号的取材或送检原文。", pair["refs"])
        elif "clinical" in roles:
            ask("clinical", "补充带目标号和检查部位的临床记录。", first["clinical"]["refs"])
    return list(needs.values())


def requests(pairs, queue):
    """A discrepancy already assigned to the recipient always takes precedence."""
    for pair in pairs:
        if not pair["images"] or pair["status"] not in ("unlinked","review"):
            continue
        left,right = pair["roles"]
        for sender,target in ((left,right),(right,left)):
            queue.setdefault(target,dict(sender=sender,target=target,topic="资料归属",task=REQUEST[target],
                                         reason="link",anchors=pair["refs"]))


def summary(pairs):
    if any(p["status"]=="conflict" for p in pairs):
        return "资料有分歧，暂停合并。"
    count = sum(p["status"] in ("direct","bridge") for p in pairs)
    if not count:
        return "资料对应关系待核，分科列示，不能据此认定同一目标。"
    return f"{len(pairs)} 组科室对照中，{count} 组有编号关联依据，仍需人工核实。"
