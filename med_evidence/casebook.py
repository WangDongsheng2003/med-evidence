"""Case-scoped evidence, follow-up work and short-lived report snapshots."""
from collections import OrderedDict
from datetime import datetime
from secrets import token_hex
from threading import Lock
from time import monotonic

from . import case_context, case_facts, case_review


class Snapshots:
    """Keep completed reports in memory only. Never retain source files or study tickets."""
    def __init__(self, limit=12, ttl=1800):
        self.limit, self.ttl = limit, ttl
        self.rows = OrderedDict()
        self.lock = Lock()

    def get(self, key):
        with self.lock:
            row = self.rows.get(key)
            if row and row[0] > monotonic():
                return row[1]
            self.rows.pop(key, None)

    def discard(self, key):
        with self.lock:
            self.rows.pop(key, None)

    def decisions(self, key):
        with self.lock:
            row = self.rows.get(key)
            return row[2] if row and row[0]>monotonic() else ()

    def remember(self, key, question, response):
        with self.lock:
            row = self.rows.get(key)
            if not row or row[0]<=monotonic():
                return None
            expires, data, decisions = row
            memory = case_context.remember(data.get("memory",{}),question,response)
            # Copy on write so archives in progress cannot see a partially updated turn.
            self.rows[key] = (expires,dict(data,memory=memory),decisions)
            return memory

    def save(self, data, decisions=()):
        key = token_hex(24)
        with self.lock:
            while len(self.rows) >= self.limit:
                self.rows.popitem(last=False)
            self.rows[key] = (monotonic()+self.ttl, data, tuple(decisions))
        return key


def collect_dates(sources, names):
    dates = []
    for role, rows in sources.items():
        for row in rows:
            if row["tool"] not in {"note","document","previous"} or row.get("duplicate_of"):
                continue
            for name,day,state in case_facts.events(row):
                if state!="已记录":
                    continue
                label = ("既往 · " if row["tool"]=="previous" else "")+names[role]+" · "+name
                if len(dates)==100:
                    return sorted(dates,key=lambda d:d["text"]), True
                dates.append(dict(text=day+"　"+label,refs=[row["id"]]))
    return sorted(dates,key=lambda d:d["text"]), False


def follow_through(sources, comparisons, names, labs, emit, guard, choose):
    """Run only checks warranted by actual observations. No new image permissions."""
    tasks = []

    def run(role, tool, cause, rows):
        guard()
        emit(dict(stage="追加核对 · "+tool,role=role))
        tasks.append(dict(role=role,tool=tool,cause=cause,rows=rows))

    # Re-read *all* original records of each implicated owner, independently
    # of the excerpt selected by the language model in the first round.
    for item in comparisons:
        if item["status"]!="conflict" and item["title"]!="事件状态待核对":
            continue
        topic = item["title"].removesuffix("待核对")
        for role in item["roles"]:
            rows = []
            for src in sources[role]:
                if src["tool"] not in {"note","document"}:
                    continue
                fields,_ = case_review.extract(role,[src])
                values = [("目标号 "+f["target"]+" " if f.get("target") else "")+f["value"]
                          for f in fields if f["label"]==topic or
                          (topic=="事件状态" and f["label"]=="事件待核") or
                          (topic=="标本时间" and f["label"].endswith("日期"))]
                if values:
                    rows.append(dict(text=names[role]+"原文记录　"+"、".join(values),refs=[src["id"]]))
                if len(rows)>=10:
                    break
            if rows:
                run(role,"二次会诊 · 原件复查",item["title"],rows)

    for role, records in sources.items():
        tools = [r for r in records if r["tool"] in
                 {"measure","box_measure","histology","anatomy","mri","lung","cxr","vision"}]
        written = [r for r in records if r["tool"] in {"document","note"}]
        if not tools or not written:
            continue
        # Link candidate report passages without claiming that they describe
        # the same lesion. Never calculate a delta across different units.
        indexed = {}
        for row in written:
            fields,_ = case_review.extract(role,[row])
            for f in fields:
                if f["label"] in {"报告尺寸","影像所见","超声记录","镜下与染色","报告原文","标本号","目标号"}:
                    source = row["id"].split(".")[0]
                    if source not in indexed or f["label"]=="报告尺寸":
                        indexed[source] = f
        if not indexed:
            continue
        pairs = []
        for r in tools:
            pixel = r["tool"] in {"measure","box_measure"} and "px" in r["text"]
            if len(indexed)>1:
                guard()
                selected = choose(role,"仅选择值得对照的一份本科文字依据。多份无法区分或没有关联时选 none，不判断是否为同一病灶。",
                                  {"读数":r["text"][:350],"候选原文":{k:f["value"] for k,f in indexed.items()}},
                                  [*indexed,"none"])
                if selected not in indexed:
                    pairs.append(dict(text="多份报告无法确定对应关系，请逐份核对。",refs=[r["id"],*(
                        f["ref"] for f in indexed.values())]))
                    continue
                f = indexed[selected]
            else:
                f = next(iter(indexed.values()))
            text = f["label"]+"　"+f["value"]
            text += "。未标定，仅并列核对像素和报告单位。" if pixel else "。请复核是否对应同一检查和目标。"
            pairs.append(dict(text=text,refs=[r["id"],f["ref"]]))
        run(role,"影像与报告对照","同时取得图像读数和本科文字记录",pairs)

    if labs["alerts"]:
        rows = [a for a in labs["alerts"] if a["refs"]]
        if rows:
            run("clinical","检验原文复查","日期、单位或对应关系待核",rows)
    return tasks


def assemble(body, sources, names, labels, comparisons, previous, tasks):
    manifest, seen = [],set()
    for role, rows in sources.items():
        for row in rows:
            prefix = row["id"].split(".")[0]
            if prefix in seen:
                continue
            seen.add(prefix)
            label = labels[row["tool"]]
            if row.get("ocr_reviewed"):
                label += " · OCR 转录（用户已核对）"
            if row.get("item"):
                label = "资料 "+str(row["item"])+" · "+label
            if row["tool"] in {"cxr","mri","anatomy"} and row["text"].startswith("既往　"):
                label = "既往 · "+label
            manifest.append(dict(id=prefix,role=role,label=label))
    manifest.sort(key=lambda m:int(m["id"][1:]))
    timeline, clipped = collect_dates(sources,names)
    old = previous["case"] if previous else None
    changes = []
    unresolved = [c for c in comparisons if c["status"]=="conflict"]
    if previous:
        for prior in old["unresolved"]:
            if prior["status"]!="conflict":
                continue
            topic = prior["title"].removesuffix("待核对")
            found = [c for c in comparisons if c["title"].startswith(topic)
                     and set(prior["roles"])<=set(c["roles"])]
            match = next((c for c in found if c["status"]=="match"), None)
            conflict = next((c for c in found if c["status"]=="conflict"), None)
            state = "仍有分歧" if conflict else "本轮记录一致，需人工确认" if match else "缺少可比原文"
            if not conflict and not match:
                unresolved.append(prior)
            changes.append(dict(text=topic+" · "+state,refs=(conflict or match or {}).get("refs",[])))
    return dict(number=old["number"] if old else "ME-"+token_hex(5).upper(),
                revision=old["revision"]+1 if old else 1,
                parent=previous["room"] if previous else None, changes=changes,
                created=datetime.now().astimezone().isoformat(timespec="minutes"),
                question=body.question,manifest=manifest,timeline=timeline,clipped=clipped,tasks=tasks,
                unresolved=[dict(title=c["title"],roles=c["roles"],status="conflict") for c in unresolved])


def describe(book, names):
    yield f'病例 {book["number"]} · 第 {book["revision"]} 版 · {book["created"]}'
    if book["parent"]:
        yield "上次会诊　"+book["parent"]
    if book.get("supplement"):
        yield book["supplement"]["message"]
    for item in book["manifest"]:
        yield f'[{item["id"]}] {names[item["role"]]} · {item["label"]}'
    for title,rows in (("关联变化",book.get("link_changes")),("上次分歧复查",book["changes"]),("病例时间线",book["timeline"])):
        if rows:
            yield title
            for row in rows:
                yield cited(row)
    if book["clipped"]:
        yield "日期超过 100 条，时间线仅列出部分记录。"
    for task in book["tasks"]:
        yield names[task["role"]]+" · "+task["tool"]+" · "+task["cause"]
        for row in task["rows"]:
            yield cited(row)


def cited(row):
    return row["text"]+" "+" ".join("["+ref+"]" for ref in row["refs"])
