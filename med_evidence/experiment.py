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
        for record, case in zip(records, json.loads(raw.decode("utf-8-sig"))["cases"]):
            if "group" in case:
                if case["group"] not in ("regression", "development", "holdout"):
                    raise ValueError("group 仅支持 regression、development 或 holdout")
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
            except qa.GenerationError:
                answer = dict(status="failed", reason="generation_error", citations=[])
            elapsed = round(retrieval_ms + 1000 * (time.perf_counter() - start), 2)
            row = qa_evaluation._score(answer, names, relevant, labels)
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--models", type=Path, default=Path("local"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("报告已存在，请选择新的输出文件")
    data = run(args.db, args.dataset, args.models)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(data, output, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
