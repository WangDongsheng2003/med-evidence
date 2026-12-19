"""Audit a frozen question set and label a copy of its completed local report."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import unicodedata


def _key(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


def _values(case):
    return {_key(text) for text in [*case.get("phrases", []), *case.get("anchors", {}).values()]
            if _key(text)}


def check(raw, previous, mixed):
    """Check labels independently of retrieval, model output and automatic splitting."""
    data = json.loads(raw.decode("utf-8-sig"))
    cases = data["cases"]
    if not cases or not previous or any(not d["cases"] for d in previous):
        raise ValueError("需要独立验证题和至少一套历史题")
    old = [c for d in previous for c in d["cases"]]
    seen = {_key(c["query"]) for c in old}
    answers = set().union(*(_values(c) for c in old))
    marked = set(mixed)
    if len(marked) != len(mixed) or not marked <= set(range(1, len(cases) + 1)):
        raise ValueError("部分有依据题编号重复或越界")
    labels = []
    for i, case in enumerate(cases, 1):
        query = _key(case["query"])
        if not query or query in seen or case.get("group") != "holdout":
            raise ValueError(f"第 {i} 题为空、重复或未标记 holdout")
        seen.add(query)
        if _values(case) & answers:
            raise ValueError(f"第 {i} 题存在历史答案短语，请核对是否复用知识点")
        refs = case["relevant"]
        pages = sorted({f"{name}#{page}" for name, numbers in refs.items() for page in numbers})
        anchors = {key: " ".join(value.split()) for key, value in case.get("anchors", {}).items()}
        if (sorted(anchors) != pages or not all(anchors.values()) or
                (pages and i in marked) or (not pages and (refs or case.get("phrases")))):
            raise ValueError(f"第 {i} 题标注页、逐页原文或分组不一致")
        category = ("single" if len(pages) == 1 else "multi") if pages else (
            "mixed" if i in marked else "unknown")
        labels.append((category, pages, anchors))
    return data, labels


def attach(raw, previous, mixed, report):
    data, labels = check(raw, previous, mixed)
    if (hashlib.sha256(raw).hexdigest() != report["dataset"]
            or data["documents"] != report["documents"] or len(labels) != len(report["cases"])):
        raise ValueError("验证题集与报告不一致")
    rows = []
    for i, (label, case, row) in enumerate(zip(labels, data["cases"], report["cases"]), 1):
        category, pages, anchors = label
        if (case["query"].strip() != row["query"] or pages != row["relevant"]
                or row.get("group") != "holdout" or row.get("anchors", {}) != anchors
                or [" ".join(p.split()) for p in case.get("phrases", [])] != row["phrases"]):
            raise ValueError(f"第 {i} 题问题或标注不一致")
        rows.append(dict(row, validation_group=category))
    return dict(report, cases=rows)


def main():
    parser = argparse.ArgumentParser(description="核对留出题集和历史题，按人工标注区分完全无依据与部分有依据")
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--previous", type=Path, action="append", required=True)
    parser.add_argument("--mixed", type=int, nargs="+", default=[], help="部分有依据、整题应拒答的题号，从 1 开始")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if bool(args.report) != bool(args.out):
        parser.error("--report 和 --out 须同时提供")
    raw = args.dataset.read_bytes()
    previous = [json.loads(path.read_text(encoding="utf-8-sig")) for path in args.previous]
    if args.report:
        report = json.loads(args.report.read_text(encoding="utf-8-sig"))
        labeled = attach(raw, previous, args.mixed, report)
        with args.out.open("x", encoding="utf-8") as out:
            json.dump(labeled, out, ensure_ascii=False, indent=2)
    else:
        check(raw, previous, args.mixed)
    print("题集 SHA-256", hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
