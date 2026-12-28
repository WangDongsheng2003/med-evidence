"""Reproducible, synthetic case workflows. Run in a separate process."""
import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import json
from pathlib import Path
from threading import Event
from time import perf_counter
from unittest.mock import patch

from . import case_actions, case_execution, mdt, vision
from .retrieval_benchmark import ratio, timings


@dataclass(frozen=True)
class Scenario:
    name: str
    question: str
    records: tuple
    required: tuple
    contains: tuple
    forbidden: tuple = ()
    absent: tuple = ()
    blocked: bool = False
    conflict: bool | None = None
    followup: str = ""
    fault: str = ""
    expected_audit: tuple = ()
    cited_answer: bool = True


def specimens(receipt):
    return (("clinical", "标本号 P31，取材日期 2026-04-29。"), ("pathology", receipt))


GAP = "核对标本编号，取材到接收相隔几天？"
SIZE = "只核对报告尺寸和单位，不要整理时间线。"
SIDE = "请核对两份记录中的目标编号和侧别。"
CASES = (
    Scenario("interval", GAP, specimens("标本号 P31，接收日期 2026-05-02。"),
             ("linkage", "timeline", "interval"), ("相隔 3 天",), conflict=False, followup="interval"),
    Scenario("different-specimen", GAP, specimens("标本号 P32，接收日期 2026-05-02。"),
             ("linkage", "timeline"), ("暂不计算间隔",), ("interval",), ("相隔 3 天",),
             blocked=True, conflict=True, followup="find_text"),
    Scenario("missing-id", GAP, specimens("接收日期 2026-05-02。"),
             ("linkage", "timeline"), ("暂不计算间隔",), ("interval",), ("相隔 3 天",),
             followup="find_text", cited_answer=False),
    Scenario("same-side", SIDE, (("radiology", "放射记录，目标编号 A8，左侧。"),
                                 ("ultrasound", "超声记录，目标编号 A8，左侧。")),
             ("linkage",), ("A8",), conflict=False),
    Scenario("opposite-side", SIDE, (("radiology", "放射记录，目标编号 A8，左侧。"),
                                     ("ultrasound", "超声记录，目标编号 A8，右侧。")),
             ("linkage",), ("左侧", "右侧", "核对"), blocked=True, conflict=True),
    Scenario("duplicate", SIDE, (("radiology", "目标编号 A8，左侧。"),
                                  ("ultrasound", "目标编号 A8，左侧。")),
             ("linkage",), ("不能互相佐证",), blocked=True,
             expected_audit=("重复原文或同一图像仅计一次，不能互相佐证。请移除重复项或提供独立原件。",)),
    Scenario("unattributed-size", SIZE, (("radiology", "模拟影像所见，原文范围约为 17 × 8 mm，请核实。"),
                                         ("clinical", "另一处历史记录 29 × 35 mm。")),
             ("measurements", "raw_sizes", "units"), ("对象待核", "17 × 8 mm"),
             ("timeline",), ("29 × 35 mm",), followup="raw_sizes"),
    Scenario("pixels", "只核对尺寸，像素能换算为毫米吗？", (("ultrasound", "长径 52 px。", "measure"),),
             ("measurements", "units"), ("不能直接换算", "52 px"), absent=("52 mm",), followup="units"),
    Scenario("lab-filter", "只核对 TSH 检验结果及单位。", (("clinical", "TSH 3.1 mIU/L，CRP 6 mg/L。"),),
             ("labs",), ("3.1 mIU/L",), ("measurements",), ("CRP",)),
    Scenario("failed-size", SIZE, (("ultrasound", "模拟超声，左叶结节约 1.6 × 0.9 cm。"),),
             ("measurements", "raw_sizes"), ("失败", "1.6 × 0.9 cm"), blocked=True,
             followup="raw_sizes", fault="measurements"),
)


def execute(scenario, local_model, execution=None):
    sources = [dict(role=role, text=text, tool=tool[0] if tool else "note")
               for role, text, *tool in scenario.records]
    body = mdt.Consultation(question=scenario.question, automatic=True, sources=sources,
                            team=[*dict.fromkeys(s["role"] for s in sources), "qc"])
    with ExitStack() as stack:
        if not local_model:
            stack.enter_context(patch.object(mdt, "local_choice", side_effect=lambda p, d, c: c[0]))
        if scenario.fault:
            stack.enter_context(patch.object(case_actions, scenario.fault, side_effect=RuntimeError("injected")))
        return mdt.conference(body, lambda event: None, Event(), None, parallel=True, execution=execution,
                              dispatcher=case_actions.next_tool if local_model else None)


def score(scenario, case, local_model=False):
    plan = case["plan"]
    actions = [a for a in plan["actions"] if a["key"] != "finish"]
    keys = [a["key"] for a in actions]
    proof = {row["id"] for row in case["evidence"]}
    lines = case["assessment"]["answer"]["lines"]
    reply = "\n".join(row["text"] for row in lines)
    audit = case["assessment"]["audit"]
    perf = case["performance"]
    runtime = perf["reliability"]
    conflict = any(c["status"] == "conflict" for c in case["comparisons"])
    checks = dict(
        tools=set(scenario.required) <= set(keys) and not set(keys).intersection(scenario.forbidden)
              and len(set(keys)) == len(keys),
        answer=all(t in reply for t in scenario.contains) and not any(t in reply for t in scenario.absent),
        evidence=bool(proof and audit["checked"]) and tuple(audit["failures"]) == scenario.expected_audit
                 and all(set(row["refs"]) <= proof for row in lines + actions)
                 and (not scenario.cited_answer or any(row["refs"] for row in lines)),
        export=case["blocked"] == scenario.blocked,
        conflict=scenario.conflict is None or (scenario.conflict == conflict and
                  any(c["status"] in ("match", "conflict") for c in case["comparisons"])),
        errors=[a["key"] for a in actions if a["state"] == "失败"] == ([scenario.fault] if scenario.fault else []),
        available=not runtime["disabled"] and not any(r["degraded"] for r in case["roles"]),
    )
    if local_model:
        checks["model"] = runtime["calls"] > 0 or perf["choice_hits"] > 0
    if scenario.followup:
        checks["followup"] = scenario.followup not in plan["initial"] and any(
            a["key"] == scenario.followup and a["state"] == "完成" and a["count"] and a["refs"]
            and any(p["label"] == a.get("after") and a["label"] in p["added"] for p in actions[:i])
            for i, a in enumerate(actions))
    if scenario.followup in ("raw_sizes", "find_text"):
        checks["replan"] = any(a["key"] == scenario.followup and a["via"].startswith("重新规划")
                               for a in actions)
    if scenario.followup == "raw_sizes":
        expected = "失败" if scenario.fault else "没有命中"
        checks["trigger"] = any(a["key"] == "measurements" and a["state"] == expected
                                and not a["count"] for a in actions)
    return dict(name=scenario.name, fault=bool(scenario.fault), checks=checks, passed=all(checks.values()),
                expected_conflict=scenario.conflict, conflict=conflict, blocked=case["blocked"],
                steps=[dict(key=a["key"], state=a["state"], count=a["count"]) for a in actions],
                model_calls=runtime["calls"] if local_model else None,
                choice_calls=perf["choice_calls"] if local_model else None,
                choice_hits=perf["choice_hits"] if local_model else None)


def summarize(rows):
    def rate(group):
        passed = sum(r["passed"] for r in group)
        return dict(n=len(group), passed=passed, rate=ratio(passed, len(group)))

    def tools(group):
        steps = [s for r in group for s in r["steps"]]
        hits = sum(s["state"] == "完成" and s["count"] > 0 for s in steps)
        return dict(n=len(steps), hits=hits, rate=ratio(hits, len(steps)),
                    empty=sum(s["state"] == "没有命中" for s in steps),
                    failed=sum(s["state"] == "失败" for s in steps))

    normal = [r for r in rows if not r["fault"]]
    faults = [r for r in rows if r["fault"]]
    comparable = [r for r in rows if r["expected_conflict"] is not None]
    counts = {key: sum(r["conflict"] == actual and r["expected_conflict"] == expected for r in comparable)
              for key, actual, expected in (("tp", True, True), ("fp", True, False),
                                             ("tn", False, False), ("fn", False, True))}
    result = dict(tasks=rate(normal), injected=rate(faults), tools=tools(normal), injected_tools=tools(faults),
                  followups=rate([r for r in rows if "followup" in r["checks"]]),
                  replans=rate([r for r in rows if "replan" in r["checks"]]),
                  conflicts=counts, **timings(normal))
    if all(r["model_calls"] is not None for r in normal):
        hits = sum(r["choice_hits"] for r in normal)
        requests = hits + sum(r["choice_calls"] for r in normal)
        result.update(model_calls=sum(r["model_calls"] for r in normal), choice_hits=hits,
                      choice_requests=requests, choice_hit_rate=ratio(hits, requests))
    return result


def replay(scenario, case, parent, local_model):
    """Measure an unchanged, same-case replay separately from independent requests."""
    child = case_execution.Execution(parent.remember())
    again = execute(scenario, local_model, child)
    perf = again["performance"]
    hits = perf["choice_hits"]
    requests = hits + perf["choice_calls"]
    passed = (score(scenario, again, local_model)["passed"] and hits > 0
              and case["assessment"]["answer"] == again["assessment"]["answer"])
    return dict(name=scenario.name, passed=passed, hits=hits, requests=requests,
                rate=ratio(hits, requests), model_calls=perf["reliability"]["calls"] if local_model else None)


def benchmark(local_model=False):
    if local_model:
        vision.check()
    rows = []
    for i, scenario in enumerate(CASES):
        execution = case_execution.Execution()
        start = perf_counter()
        case = execute(scenario, local_model, execution)
        ms = round(1000 * (perf_counter() - start), 3)
        rows.append(dict(ms=ms, **score(scenario, case, local_model)))
        if i == 0:
            repeat = replay(scenario, case, execution, local_model)
    return dict(mode="local" if local_model else "fixture", summary=summarize(rows), rows=rows, replay=repeat)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-model", action="store_true", help="use the configured local model service")
    parser.add_argument("--out", type=Path, help="new file for aggregate metrics and sanitized per-task checks")
    args = parser.parse_args()
    if args.out and (args.out.suffix.lower() != ".json" or args.out.exists()):
        parser.error("--out 需要一个尚不存在的 JSON 文件路径")
    result = benchmark(args.local_model)
    if args.out:
        args.out.parent.mkdir(exist_ok=True, parents=True)
        with args.out.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2, ensure_ascii=False)
    print(result["mode"], result["summary"])
    print("replay", result["replay"])
    for row in result["rows"]:
        if not row["passed"]:
            print(row["name"], [k for k, v in row["checks"].items() if not v])
    return int(not result["replay"]["passed"] or not all(r["passed"] for r in result["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
