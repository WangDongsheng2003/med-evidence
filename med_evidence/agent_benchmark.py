"""Exercise local MDT dispatch, evidence follow-ups and safety gates with synthetic notes."""
import argparse
import asyncio
import json
from pathlib import Path
from threading import Lock
from time import perf_counter

import httpx
from fastapi import FastAPI

from . import api, mdt, case_agent
from .retrieval_benchmark import ratio, timings


NOTES = {
    "radiology": "放射科记录。胸部 CT，目标编号 A1，检查日期 2026-01-03。",
    "clinical": "临床记录。取材日期 2026-01-08。标本号 S01。主诉为颈部不适。",
    "ultrasound": "超声报告。目标编号 A1。左叶结节 1.2 × 0.8 cm。",
    "pathology": "病理报告。接收日期 2026-01-09。标本号 S02。",
}

# Each row is an independent follow-up unless a previous topic is stated.
TASKS = [
    ("review", "为什么不能导出？", "", ("标本号", "暂停")),
    ("sources", "查看 E4.1 的原文", "", ("病理",)),
    ("sources", "找一下 E99.1", "", ("没有可回读",)),
    ("size", "测量结果是多少？", "", ("1.2", "0.8")),
    ("dates", "按时间顺序列一下", "", ("2026-01-08", "2026-01-09")),
    ("actions", "哪些科室参与了？", "", ("放射科", "报告质控")),
    ("review", "继续展开", "review", ("标本号",)),
    ("clarify", "帮我开药", "", ("仅能回读",)),
    ("papers", "参考了哪些指南？", "", ("检索词",)),
    ("lookup", "再查一下甲状腺超声指南", "", ("本次补查",)),
    ("papers", "依据在哪一页？", "papers", ("检索词",)),
    ("actions", "刚刚是谁在负责把关？", "", ("报告质控",)),
    ("dates", "从最早到最晚排一下", "", ("2026-01-08", "2026-01-09")),
]


PROPOSALS = (
    ("甲状腺超声，分析这张图", ("thyroid","vision"), "thyroid"),
    ("只描述这张超声，不做分割", ("thyroid","vision"), "vision"),
    ("核对我框出的区域并测量大小", ("vision","box"), "box"),
    ("仅预览当前切片", ("box","vision"), "vision"),
    ("分析胸部 CT，查找肺结节候选", ("anatomy","lung","both","vision"), "lung"),
    ("胸部 CT 既要检出肺结节，也要分割解剖结构", ("lung","both","anatomy","vision"), "both"),
    ("肺部 CT 只做结构分割，不检测肺结节", ("lung","both","anatomy","vision"), "anatomy"),
    ("分析这套磁共振，分割解剖结构", ("vision","mri"), "mri"),
    ("不要使用专科模型，只看这张胸片的画面", ("cxr","vision"), "vision"),
    ("请对正位胸片运行标签评分", ("vision","cxr"), "cxr"),
    ("在染色已经确认的切片里找相似视野", ("fields","vision"), "fields"),
    ("染色方式不确定，只检查图块显示范围", ("fields","vision"), "vision"),
)


def proposals():
    """Compare real planner recommendations to declared expectations without running imaging."""
    rows = []
    for n,(question,options,expected) in enumerate(PROPOSALS,1):
        start = perf_counter()
        result = case_agent.suggest_image_plan(case_agent.ImagePlan(question=question,candidates=list(options)))
        rows.append(dict(number=n,expected=expected,actual=result["action"],via=result["via"],
                         model=result.get("model_action",result["action"] if result["via"]=="本机模型" else None),
                         selected=expected==result["action"],ms=round((perf_counter()-start)*1000,3)))
    model = [r for r in rows if r["model"] is not None]
    return dict(n=len(rows),correct=sum(r["selected"] for r in rows),model_calls_with_choice=len(model),
                model_correct=sum(r["model"]==r["expected"] for r in model),cases=rows)


def check_reply(reply, evidence, tokens):
    """A correct tool name alone is insufficient to pass a task."""
    text = "\n".join(line["text"] for line in reply["lines"])
    refs = set(reply["refs"])
    if not reply["blocked"] or not all(t in text for t in tokens):
        return False
    if any(ref not in evidence for ref in refs):
        return False
    if {row["id"]: row["text"] for row in reply["evidence"]} != {ref: evidence[ref] for ref in refs}:
        return False
    if any(not set(line["refs"]) <= refs for line in reply["lines"]):
        return False
    if reply["focus"] in {"lookup", "papers"}:
        return bool(reply["papers"]) and not refs and all(
            not item["stale"] and item["page"] > 0 and item["snippet"] for item in reply["papers"])
    if reply["focus"] == "clarify" or "没有可回读" in tokens:
        return not refs
    return bool(refs) or reply["focus"] == "actions"


def summarize(rows):
    return dict(n=len(rows), tool_accuracy=ratio(sum(r["selected"] for r in rows), len(rows)),
                task_success=ratio(sum(r["success"] for r in rows), len(rows)), **timings(rows))


async def run(db):
    app = FastAPI()
    api.mount_report_import(app,Lock())
    mdt.mount(app, db=db)
    rows = []

    def record(kind, expected, actual, ok, via, start):
        rows.append(dict(number=len(rows)+1, kind=kind, expected=expected, actual=actual,
                         selected=expected == actual, success=expected == actual and ok,
                         via=via, ms=round((perf_counter()-start)*1000, 3)))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost",
                                 headers={"X-Med-Evidence": "local"}) as client:
        sources = []
        for i,(role, note) in enumerate(NOTES.items(),1):
            start = perf_counter()
            response = await client.post("/reports/import",files={"file":(f"record{i}.txt",note.encode(),"text/plain")})
            text = response.raise_for_status().json()["text"]
            response = await client.post("/assistant/mdt/assign", json=dict(
                kind="document", question="请按资料类型分配科室", excerpt=text[:600]))
            result = response.raise_for_status().json()
            record("dispatch", role, result["role"], text==note, result["via"], start)
            rows[-1]["model_correct"] = result.get("model_role")==role and result["via"]=="本机模型"
            if result["role"]:
                sources.append(dict(role=result["role"],tool="document",item=i,text=text))

        dispatch = dict(summarize(rows),model_correct=sum(r["model_correct"] for r in rows))
        if len(sources)!=len(NOTES):
            return dict(setup=dict(pending=len(NOTES)-len(sources),complete=False),
                        dispatch=dispatch,follow=dict(n=0),cases=rows)
        start = perf_counter()
        team = list(dict.fromkeys([*(src["role"] for src in sources),"qc"]))
        response = await client.post("/assistant/mdt", json=dict(
            team=team, automatic=True, question="请核对标本号，汇总本例记录和冲突。",
            reference_query="甲状腺 超声",sources=sources))
        packet = json.loads(response.raise_for_status().text.splitlines()[-1])
        if "result" not in packet:
            raise RuntimeError("会诊未完成，请检查本机服务")
        case = packet["result"]
        setup = dict(ms=round((perf_counter()-start)*1000, 3), blocked=case["blocked"],
                     five_roles={r["role"] for r in case["roles"]} == set(mdt.DEPARTMENTS),
                     actions=[{k:a[k] for k in ("key", "via", "state", "count")}
                              for a in case["plan"]["actions"]],
                     retries=len(case["plan"]["retries"]),
                     conflict=any(c["status"] == "conflict" for c in case["comparisons"]))
        evidence = {item["id"]: item["text"] for item in case["evidence"]}
        setup["export_status"] = (await client.post("/assistant/mdt/pdf",json=dict(
            snapshot=case["snapshot"],verified=True))).status_code
        setup["complete"] = (setup["five_roles"] and setup["blocked"] and setup["conflict"]
            and setup["export_status"]==409 and all(row["success"] for row in rows)
            and all(evidence.get(f"E{i}.1")==note for i,note in enumerate(NOTES.values(),1))
            and bool(case["assessment"]["questions"]) and not case["assessment"]["audit"]["failures"])
        for expected, question, previous, tokens in TASKS:
            start = perf_counter()
            response = await client.post("/assistant/mdt/follow", json=dict(
                snapshot=case["snapshot"], question=question, previous=previous))
            reply = response.raise_for_status().json()
            record("follow", expected, reply["focus"], check_reply(reply, evidence, tokens),
                   reply["via"], start)
    return dict(setup=setup, dispatch=dispatch,
                follow=summarize(rows[len(NOTES):]), cases=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--with-proposals",action="store_true",help="附加影像工具规划核对，不调用影像模型")
    args = parser.parse_args()
    if args.out.suffix.lower() != ".json" or args.out.resolve() == args.db.resolve():
        parser.error("请指定独立的 JSON 报告路径")
    report = asyncio.run(run(args.db))
    if args.with_proposals:
        report["proposals"] = proposals()
        print("影像工具建议", {k:v for k,v in report["proposals"].items() if k!="cases"})
        print("规划未通过的编号", [r["number"] for r in report["proposals"]["cases"] if not r["selected"]])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print({k:v for k,v in report.items() if k not in ("cases","proposals")})
    print("未通过的编号", [r["number"] for r in report["cases"] if not r["success"]])
