"""Per-case dispatch, limited resource use and directed requests for original records."""
from concurrent.futures import ThreadPoolExecutor
from threading import Condition, Event
from time import monotonic
from uuid import uuid4

from . import case_fusion, case_review


class TimeLimit(Exception):
    """The server's active work allowance expired. Never publish a partial snapshot."""


class Control:
    """Pause between steps. A running inference can still poll the cancellation event."""

    def __init__(self, timeout=600, *, active_seconds=1800):
        self.ticket = uuid4().hex
        self.stopped = Event()
        self.timeout = timeout
        self.condition = Condition()
        self.deadline = None
        self.until = monotonic()+active_seconds

    def remaining(self):
        with self.condition:
            now = self.deadline-self.timeout if self.deadline is not None else monotonic()
            return self.until-now

    def wait(self, seconds):
        # Native inference workers already poll this stop signal and kill their child.
        return self.stopped.wait(seconds) or self.remaining()<=0

    def is_set(self):
        return self.stopped.is_set() or self.remaining()<=0

    def change(self, action):
        with self.condition:
            if self.stopped.is_set():
                return "stopped"
            if action == "cancel":
                self.stopped.set()
            elif action == "pause":
                if self.deadline is None:
                    self.deadline = monotonic() + self.timeout
            elif action == "resume":
                if self.deadline is not None:
                    if monotonic()>=self.deadline:
                        self.stopped.set()
                    self.until += monotonic()-(self.deadline-self.timeout)
                self.deadline = None
            else:
                raise ValueError("unknown action")
            self.condition.notify_all()
            return "stopped" if self.stopped.is_set() else "paused" if self.deadline else "running"

    def checkpoint(self):
        with self.condition:
            while self.deadline is not None and not self.stopped.is_set():
                remaining = self.deadline - monotonic()
                if remaining <= 0:
                    self.stopped.set()
                    self.condition.notify_all()
                    break
                self.condition.wait(remaining)
            if self.stopped.is_set():
                raise InterruptedError
            if self.remaining()<=0:
                raise TimeLimit


FOCUS = {
    "clinical":"核对主诉、检验和送检记录",
    "radiology":"核对检查部位、侧别和影像所见",
    "ultrasound":"核对目标、径线和计量单位",
    "pathology":"核对标本来源、取材与接收登记",
    "qc":"检查来源、冲突与缺项",
}
TOPICS = {
    "specimen":("clinical","ultrasound","pathology"),
    "target":("radiology","ultrasound","pathology"),
    "history":("clinical",),
    "measurement":("radiology","ultrasound"),
    "imaging":("radiology",),
    "fields":("pathology",),
}


def decompose(plan, labels, names):
    jobs = []
    for role in plan["order"]:
        tools = plan["inputs"].get(role,[])
        action = FOCUS[role]
        if role in TOPICS.get(plan["key"],()):
            action = plan["goal"]+"，"+action
        if not tools and role!="qc":
            action = "检查本科缺项"
        jobs.append(dict(role=role,task=action,tools=[labels[k] for k in tools],
                         depends=[k for k in names if k!="qc"] if role=="qc" else []))
    return jobs


def requests_for_review(order, comparisons, nominations, first, pairs):
    """At most one request per owner. Factual discrepancies outrank elective reviews."""
    queue = {}
    for finding in comparisons:
        if finding["status"]=="match" or (finding["status"]=="review" and len(finding["roles"])<2
                                           and finding["title"]!="事件状态待核对"):
            continue
        owners = finding["roles"]
        for target in owners:
            sender = next((k for k in owners if k!=target),"qc")
            action = case_review.follow_up(target,[finding])[0]["action"]
            queue.setdefault(target,dict(sender=sender,target=target,topic=finding["title"],
                                         task=action,reason=finding["status"],anchors=finding["refs"]))
    case_fusion.requests(pairs,queue)
    for sender in order:
        target = nominations.get(sender)
        if not target or target==sender or target=="qc" or target not in order or not first[target]["refs"]:
            continue
        queue.setdefault(target,dict(sender=sender,target=target,topic="复核依据",
                                     task=FOCUS[target],reason="peer",anchors=[]))
    return [queue[k] for k in order if k in queue]


def reply(job, rows, opinion, choose):
    """Only the recipient reads its own sources. Return references, never replace values."""
    anchors = set(job["anchors"])
    own = [row for row in rows if row["tool"] in ("note","document")]
    if job["reason"]=="link":
        # A model-selected passage or a pixel readout cannot establish identity.
        found = [r["id"] for r in own if any(case_review.identifiers(r["text"]))][:3]
        return dict(sender=job["sender"],target=job["target"],task=job["task"],topic=job["topic"],
                    reason="link",answer=("已回查编号原文，仍需对方记录佐证。" if found else
                                         "本科未找到可核对的编号原文，请补充资料。"),refs=found)
    exact = [r for r in own if r["id"] in anchors]
    candidates = exact or sorted(own,key=lambda r:(r["id"] in opinion["refs"],r.get("rank",0)))[:4]
    refs = [r["id"] for r in exact]
    if job["reason"]=="peer" and not candidates:
        refs = [r["id"] for r in rows if r["id"] in opinion["refs"] and r["tool"] in {
            "histology","measure","box_measure","anatomy","mri","lung","cxr","quality"}]
        if refs:
            return dict(sender=job["sender"],target=job["target"],task=job["task"],topic=job["topic"],
                        reason=job["reason"],answer="仅返回已有工具读数，需结合原件核实。",refs=refs)
    if not refs and candidates:
        choices = [r["id"] for r in candidates]+["none"]
        pick = choose(job["target"],"根据对方核查请求选择一条直接相关的本科原文。无依据选 none。",
                      {"请求":job["task"],"原文":candidates},choices)
        if pick in choices[:-1]:
            refs = [pick]
    if job["reason"]=="conflict":
        answer = "原始记录仍有分歧，请人工确认。"
    elif not refs:
        answer = "未取得对应原文，请补充资料。"
    elif job["reason"]=="review":
        answer = "已返回本科原件，尚需核实对应关系。"
    else:
        answer = "已返回相关原文，请核对适用范围。"
    return dict(sender=job["sender"],target=job["target"],task=job["task"],topic=job["topic"],
                reason=job["reason"],answer=answer,refs=refs)


def dispatch(plan, first, checks, followups, comparisons, nominations, sources, names,
             consult, choose, emit, guard):
    order = plan["order"]
    specialists = [r for r in order if r!="qc"]
    visits = {r:[] for r in order}
    rounds = []
    deliveries = []

    def begin(title, roles):
        guard()
        rounds.append(dict(title=title,roles=roles))
        emit(dict(stage=title,round=len(rounds),participants=roles))

    def visit(role, incoming):
        guard()
        consult(role,incoming)
        guard()
        visits[role].append(uuid4().hex)
        missing = first[role]["status"]=="missing"
        emit(dict(stage="本科资料缺失" if missing else "本科处理完成",role=role,
                  state="missing" if missing else "done",round=len(rounds)))

    with ThreadPoolExecutor(max_workers=min(4,len(specialists)),thread_name_prefix="case") as pool:
        begin("分科处理",order)
        work = [pool.submit(visit,k,None) for k in specialists]
        for future in work:
            future.result()
        visit("qc",None)
        if set(first)!=set(order):
            raise ValueError("missing opinion")
        findings = case_review.cross_check(first,names)
        plan["fusion"] = case_fusion.compare(first,sources,names,findings)
        if plan["fusion"]:
            emit(dict(stage="核对多模态证据与资料归属",role="qc"))
        if len(specialists)==1 and not any(c["status"]=="conflict" for c in findings):
            role = specialists[0]
            comparisons.extend(findings)
            deliveries.append((role,"qc"))
            for k in order:
                checks[k] = "缺少其他科室的独立证据，无法交叉核对。"
                followups[k] = case_review.follow_up(k,findings)
            conclusion = "单科资料，完成来源与缺项检查"
        else:
            begin("交换意见",order)
            inbox = {k:{r:first[r] for r in order if r!=k} for k in order}
            deliveries.extend((r,k) for k in order for r in inbox[k])
            work = [pool.submit(visit,k,inbox[k]) for k in specialists]
            for future in work:
                future.result()
            visit("qc",inbox["qc"])
            conclusion = "交叉复核结束，无需发起额外核查"
        jobs = requests_for_review(order,comparisons,nominations,first,plan["fusion"]) if len(rounds)==2 else []
        responses = []
        if jobs:
            begin("定向核查",[j["target"] for j in jobs])
            for job in jobs:
                guard()
                target = job["target"]
                emit(dict(stage=job["task"],role=target,sender=job["sender"],state="request",round=3))
                response = reply(job,sources[target],first[target],choose)
                guard()
                responses.append(response)
                visits[target].append(uuid4().hex)
                emit(dict(stage=response["answer"],role=target,sender=job["sender"],state="reply",round=3))
            conclusion = "已回传核查结果，保留分歧待人工核实" if any(
                r["reason"]=="conflict" for r in responses) else "核查已回传，本轮不重复追问"
        guard()
    plan.update(rounds=rounds,handoffs=responses,conclusion=conclusion)
    return dict(room=uuid4().hex,visits=visits,deliveries=deliveries)


def describe(plan,names):
    text = ["协同过程"]
    if plan.get("requested"):
        text.append("提问重点　"+"、".join(plan["requested"]))
    for job in plan["jobs"]:
        tools = "、".join(job["tools"])
        text.append(names[job["role"]]+"　"+job["task"]+(" · "+tools if tools else ""))
    for index,phase in enumerate(plan["rounds"],1):
        text.append(f'第 {index} 轮 · {phase["title"]}　'+"、".join(names[k] for k in phase["roles"]))
    for job in plan["handoffs"]:
        refs = " ".join("["+ref+"]" for ref in job["refs"])
        text.append(f'{names[job["sender"]]} → {names[job["target"]]}　{job["task"]}　{job["answer"]} {refs}'.rstrip())
    for receipt in plan.get("receipts",[]):
        refs = " ".join("["+ref+"]" for ref in receipt["refs"])
        text.append(f'质控补查 · {receipt["label"]}　{receipt["message"]} {refs}'.rstrip())
    text.extend(plan["retries"])
    return [*text,plan["conclusion"]]
