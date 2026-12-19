"""Compare four retrievers and two local QA paths on a frozen, labeled dataset."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import time

from . import evaluation, library, multisearch, qa, qa_evaluation
from .hybrid import HybridSearch
from .index import search_index
from .inference import LocalEncoder, LocalReranker
from .vectors import VectorSearch


def _check_anchors(db, documents, relevant, anchors, number):
    """Require one verifiable excerpt per document/page before inference."""
    if not relevant or not isinstance(anchors, dict) or set(anchors) != set(relevant):
        raise ValueError(f"第 {number} 题的 anchors 必须覆盖且仅覆盖标注页")
    checked = {}
    for key, excerpt in anchors.items():
        name, page = key.rsplit("#", 1)
        phrase = qa_evaluation._normalize(excerpt) if isinstance(excerpt, str) else ""
        chunks = db.execute("SELECT text FROM chunks WHERE hash=? AND page=?",
                            (documents[name], int(page)))
        if not phrase or not any(phrase in qa_evaluation._normalize(text) for text, in chunks):
            raise ValueError(f"第 {number} 题的标注原文未在对应页的片段中找到")
        checked[key] = phrase
    return checked


def _coverage(items, names, anchors):
    """A phrase on another page or spanning two chunks cannot satisfy this label."""
    pages, matched = set(), set()
    for item in items:
        page = f"{names[item['sha256']]}#{item['page']}"
        pages.add(page)
        if page in anchors and anchors[page] in qa_evaluation._normalize(item["text"]):
            matched.add(page)
    return dict(pages=sorted(pages), matched=sorted(matched))


def run(db_path, dataset, models, *, k=3, decompose=False, verify_parts=False):
    model = qa.LocalChat(models / "generator/model.gguf")
    vector = VectorSearch(LocalEncoder(models / "encoder"))
    scorer = LocalReranker(models / "reranker")
    methods = {
        "BM25": search_index, "Vector": vector, "RRF": HybridSearch(vector, 10),
        "RRF+Rerank": HybridSearch(vector, 10, reranker=scorer),
    }
    return compare(db_path, dataset, methods, model, k, decompose=decompose, verify_parts=verify_parts)


def compare(db_path, dataset, methods, model, k, *, decompose=False, verify_parts=False):
    decompose = decompose or verify_parts
    raw = dataset.read_bytes()
    fingerprint = hashlib.sha256(raw).hexdigest()
    with library._snapshot(db_path) as db:
        meta, names, cases = evaluation._dataset(db, dataset, k)
        cases = [(q, relevant, qa_evaluation._phrases(labels, relevant, i))
                 for i, (q, relevant, labels) in enumerate(cases, 1)]
        if not any(relevant for _, relevant, _ in cases):
            raise ValueError("请至少标注一道有依据的问题")
        records = [dict(query=q, relevant=sorted(relevant), phrases=labels, ranked={}, scores={})
                   for q, relevant, labels in cases]
        inputs = json.loads(raw.decode("utf-8-sig"))["cases"]
        for number, (record, case) in enumerate(zip(records, inputs), 1):
            if decompose:
                record["subqueries"] = multisearch.split(record["query"], k)
            if "anchors" in case:
                record["anchors"] = _check_anchors(db, meta["documents"], record["relevant"],
                                                   case["anchors"], number)
            if "group" in case:
                if case["group"] not in ("regression", "development", "holdout",
                                         "double", "triple", "cross", "exception"):
                    raise ValueError("未知的题组 group")
                record["group"] = case["group"]
        retrieval, local = {}, {}
        prepared = {}
        for name, search in methods.items():
            rows = []
            for record, (q, relevant, labels) in zip(records, cases):
                start = time.perf_counter()
                routed = multisearch.routed(search, record.get("subqueries"))
                hits, n = qa._context(db, q, routed, k, 1600)
                plan = None
                if verify_parts and name in ("BM25", "RRF"):
                    plan = qa.prepare_parts(db, search, record["subqueries"], hits, k, 1600)
                elapsed = round(1000 * (time.perf_counter() - start), 2)
                ranked = [f"{names[h['sha256']]}#{h['page']}" for h in hits]
                record["ranked"][name] = ranked
                if name in ("BM25", "RRF"):
                    prepared[name, q] = (hits, n, elapsed, plan)
                row = dict(relevant=bool(relevant), ms=elapsed, **evaluation.score(relevant, ranked))
                if labels:
                    row["phrases"] = all(any(s in " ".join(h['text'].split()) for h in hits) for s in labels)
                if relevant:
                    row["covered"] = relevant <= set(ranked)
                rows.append(row)
            positives = [r for r in rows if r["relevant"]]
            metrics = {key: evaluation._average(positives, key)
                       for key in ("hit", "recall", "rr", "covered")}
            metrics["phrases"] = evaluation._average([r for r in positives if "phrases" in r], "phrases")
            metrics["median_ms"] = round(statistics.median(r["ms"] for r in rows), 2)
            retrieval[name] = metrics

    # Release the SQLite snapshot before slow inference. Both paths use the
    # exact passages that were just scored, never the answer labels.
    for name in ("BM25", "RRF"):
        rows = []
        for record, (q, relevant, labels) in zip(records, cases):
            hits, n, retrieval_ms, plan = prepared[name, q]
            model.last_usage = None
            called = False
            raw = None
            calls = []
            parts = record.get("subqueries", [])

            def generate(messages):
                nonlocal called, raw
                called = True
                try:
                    raw = model(messages)
                finally:
                    calls.append(qa.token_counts(model.last_usage))
                return raw

            start = time.perf_counter()
            try:
                answer = qa._decide(q, hits, n, generate, ["strict"], parts, plan)["strict"]
            except qa.OutputLimit:
                answer = dict(status="failed", reason="output_limit", citations=[])
            except qa.GenerationError:
                answer = dict(status="failed", reason="generation_error", citations=[])
            selected = answer["citations"]
            if plan is None:
                answer = qa.focus_answer(q, answer, parts=parts)
            elapsed = round(retrieval_ms + 1000 * (time.perf_counter() - start), 2)
            row = qa_evaluation._score(answer, names, relevant, labels)
            if verify_parts:
                row["part_checks"] = answer.get("part_checks", [])
                row["lookups"] = len(plan["looked_up"]) if plan else 0
            elif decompose:
                # Re-score the same selection with the original checks. No second inference.
                control = answer
                if parts and answer["status"] != "failed":
                    control = qa._decide(q, hits, n, lambda _: raw, ["strict"])["strict"]
                    control = qa.focus_answer(q, control)
                row["split_only"] = qa_evaluation._score(control, names, relevant, labels)
                if "anchors" in record:
                    row["split_only"]["matched"] = _coverage(
                        control["citations"], names, record["anchors"])["matched"]
            if "anchors" in record:
                stages = dict(retrieved=hits, first=selected[:1], selected=selected,
                              primary=answer["citations"])
                row["coverage"] = {step: _coverage(items, names, record["anchors"])
                                   for step, items in stages.items()}
            row["supplementary"] = answer.get("supplementary", [])
            usage = ({key: sum(item[key] for item in calls) for key in calls[0]}
                     if calls and all(calls) else None)
            row.update(ms=elapsed, usage=usage, model_called=called, model_calls=len(calls))
            record["scores"][name] = row
            rows.append(row)
        local[name] = dict(**qa_evaluation._summary(rows),
                           skipped_model=sum(not r["model_called"] for r in rows),
                           median_ms=round(statistics.median(r["ms"] for r in rows), 2),
                           total_tokens=sum(sum(r["usage"].values()) for r in rows if r["usage"]))
    if fingerprint != hashlib.sha256(dataset.read_bytes()).hexdigest():
        raise ValueError("题集已改变，请重新评测")
    return dict(version=1, k=k, dataset=fingerprint, documents=meta.pop("documents"),
                settings={key: val for key, val in meta.items() if key != "k"},
                cases=records, retrieval=retrieval, local=local)


def with_baseline(data, previous, *, compare_retrieval=False):
    """Compare changed ranks only with explicit opt-in and an identical dataset digest."""
    metadata = ("version", "documents", "settings", "k")
    if compare_retrieval:
        metadata += ("dataset",)
    if (any(data[key] != previous[key] for key in metadata)
            or len(data["cases"]) != len(previous["cases"])):
        raise ValueError("基线报告的文献、配置或题数不匹配")
    cases = []
    fields = ("outcome", "reason", "full_coverage", "exact_pages", "all_phrases")
    for i, (row, old) in enumerate(zip(data["cases"], previous["cases"]), 1):
        if (any(row[key] != old[key] for key in ("query", "relevant", "phrases"))
                or (not compare_retrieval and row["ranked"] != old["ranked"])
                or row["ranked"].keys() != old["ranked"].keys()
                or row.get("group") != old.get("group")
                or row.get("anchors") != old.get("anchors")
                or row["scores"].keys() != old["scores"].keys()):
            raise ValueError(f"第 {i} 题的题目、分组、标注或检索结果不匹配")
        baseline = {}
        for name, score in old["scores"].items():
            baseline[name] = {key: score[key] for key in fields if key in score}
            baseline[name]["completion_tokens"] = (score.get("usage") or {}).get("completion_tokens")
            if compare_retrieval and "coverage" in score:
                baseline[name]["coverage"] = score["coverage"]
        if compare_retrieval:
            row = dict(row, original_ranked=old["ranked"])
        cases.append(dict(row, baseline=baseline))
    return dict(data, cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--models", type=Path, default=Path("local"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, help="用相同题目与候选页的历史报告对照")
    parser.add_argument("--decompose", action="store_true", help="分路检索并用同一次生成对照原证据检查")
    parser.add_argument("--verify-parts", action="store_true", help="分路检索后逐个子问题补查与选证")
    parser.add_argument("--retrieval-baseline", type=Path, help="比较同一冻结题集的不同候选排名")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("报告已存在，请选择新的输出文件")
    if args.baseline and args.retrieval_baseline:
        parser.error("只可选一种基线")
    path = args.baseline or args.retrieval_baseline
    previous = json.loads(path.read_text(encoding="utf-8-sig")) if path else None
    data = run(args.db, args.dataset, args.models, decompose=args.decompose, verify_parts=args.verify_parts)
    if previous is not None:
        data = with_baseline(data, previous, compare_retrieval=bool(args.retrieval_baseline))
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(data, output, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
