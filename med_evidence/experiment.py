"""Compare four retrievers and two local QA paths on a frozen, labeled dataset."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import time

from . import evaluation, library, qa, qa_evaluation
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


def run(db_path, dataset, models, *, k=3):
    model = qa.LocalChat(models / "generator/model.gguf")
    vector = VectorSearch(LocalEncoder(models / "encoder"))
    scorer = LocalReranker(models / "reranker")
    methods = {
        "BM25": search_index, "Vector": vector, "RRF": HybridSearch(vector, 10),
        "RRF+Rerank": HybridSearch(vector, 10, reranker=scorer),
    }
    return compare(db_path, dataset, methods, model, k)


def compare(db_path, dataset, methods, model, k):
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
                hits, n = qa._context(db, q, search, k, 1600)
                elapsed = round(1000 * (time.perf_counter() - start), 2)
                ranked = [f"{names[h['sha256']]}#{h['page']}" for h in hits]
                record["ranked"][name] = ranked
                if name in ("BM25", "RRF"):
                    prepared[name, q] = (hits, n, elapsed)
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
            hits, n, retrieval_ms = prepared[name, q]
            model.last_usage = None
            called = False

            def generate(messages):
                nonlocal called
                called = True
                return model(messages)

            start = time.perf_counter()
            try:
                answer = qa._decide(q, hits, n, generate, ["strict"])["strict"]
            except qa.OutputLimit:
                answer = dict(status="failed", reason="output_limit", citations=[])
            except qa.GenerationError:
                answer = dict(status="failed", reason="generation_error", citations=[])
            selected = answer["citations"]
            answer = qa.focus_answer(q, answer)
            elapsed = round(retrieval_ms + 1000 * (time.perf_counter() - start), 2)
            row = qa_evaluation._score(answer, names, relevant, labels)
            if "anchors" in record:
                stages = dict(retrieved=hits, first=selected[:1], selected=selected,
                              primary=answer["citations"])
                row["coverage"] = {step: _coverage(items, names, record["anchors"])
                                   for step, items in stages.items()}
            row["supplementary"] = answer.get("supplementary", [])
            row.update(ms=elapsed, usage=model.last_usage, model_called=called)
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


def with_baseline(data, previous):
    """Pair scores only after inference, checking the actual labels and ranked pages."""
    metadata = ("version", "documents", "settings", "k")
    if (any(data[key] != previous[key] for key in metadata)
            or len(data["cases"]) != len(previous["cases"])):
        raise ValueError("基线报告的文献、配置或题数不匹配")
    cases = []
    fields = ("outcome", "reason", "full_coverage", "exact_pages", "all_phrases")
    for i, (row, old) in enumerate(zip(data["cases"], previous["cases"]), 1):
        if (any(row[key] != old[key] for key in ("query", "relevant", "phrases", "ranked"))
                or row.get("group") != old.get("group")
                or row.get("anchors") != old.get("anchors")
                or row["scores"].keys() != old["scores"].keys()):
            raise ValueError(f"第 {i} 题的题目、分组、标注或检索结果不匹配")
        baseline = {}
        for name, score in old["scores"].items():
            baseline[name] = {key: score[key] for key in fields if key in score}
            baseline[name]["completion_tokens"] = (score.get("usage") or {}).get("completion_tokens")
        cases.append(dict(row, baseline=baseline))
    return dict(data, cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--models", type=Path, default=Path("local"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, help="用相同题目与候选页的历史报告对照")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("报告已存在，请选择新的输出文件")
    previous = json.loads(args.baseline.read_text(encoding="utf-8-sig")) if args.baseline else None
    data = run(args.db, args.dataset, args.models)
    if previous is not None:
        data = with_baseline(data, previous)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(data, output, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
