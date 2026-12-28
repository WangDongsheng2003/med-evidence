"""Offline, page-level retrieval comparisons and local extractive citation audits."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from math import ceil, log2
from pathlib import Path
import sqlite3
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from . import evaluation, experiment, library, multisearch, qa, qa_evaluation
from .hybrid import HybridSearch
from .index import search_index
from .inference import LocalEncoder, LocalReranker
from .vectors import VectorSearch


def ndcg(relevant, ranked, k):
    """Binary gain per distinct document/page, with duplicate chunks consuming ranks."""
    if not relevant:
        return None
    seen = set()
    gain = 0.0
    for rank, page in enumerate(ranked[:k], 1):
        if page in relevant and page not in seen:
            gain += 1 / log2(rank + 1)
            seen.add(page)
    return gain / sum(1 / log2(i + 2) for i in range(min(k, len(relevant))))


def timings(rows):
    values = sorted(r["ms"] for r in rows)
    return dict(p50_ms=round(median(values), 2), p95_ms=values[ceil(.95 * len(values)) - 1])


def ratio(n, d):
    return round(n / d, 6) if d else None


def audit(result, hits, names, relevant, anchors):
    """Check returned citations against the exact evidence supplied to the model."""
    valid = pages = matched = 0
    for item in result["citations"]:
        if item not in hits:
            continue
        valid += 1
        page = f"{names[item['sha256']]}#{item['page']}"
        if page in relevant:
            pages += 1
            if not anchors or anchors[page] in qa_evaluation._normalize(item["text"]):
                matched += 1
    return dict(cited=len(result["citations"]), intact=valid, correct_page=pages, correct=matched)


def summary(rows):
    positives = [r for r in rows if r["positive"]]
    negatives = [r for r in rows if not r["positive"]]
    info = dict(n=len(rows), positive=len(positives), negative=len(negatives),
                recall=evaluation._average(positives, "recall"),
                mrr=evaluation._average(positives, "rr"),
                ndcg=evaluation._average(positives, "ndcg"),
                empty_rate=evaluation._average(negatives, "empty"), **timings(rows))
    if "outcome" in rows[0]:
        info.update(qa_evaluation._summary(rows))
        for key in ("cited", "intact", "correct_page", "correct"):
            info[key] = sum(r[key] for r in rows)
        info["citation_accuracy"] = ratio(info["correct"], info["cited"])
    return info


def load_cases(db, datasets, k):
    records, groups = [], []
    for group, path in enumerate(datasets, 1):
        meta, names, cases = evaluation._dataset(db, path, k)
        raw = path.read_bytes()
        labels = json.loads(raw.decode("utf-8-sig"))["cases"]
        groups.append(sha256(raw).hexdigest())
        for i, ((query, relevant, phrases), label) in enumerate(zip(cases, labels), 1):
            anchors = (experiment._check_anchors(db, meta["documents"], relevant, label["anchors"], i)
                       if "anchors" in label else {})
            records.append((group, i, query, relevant, names, anchors,
                            qa_evaluation._phrases(phrases, relevant, i)))
    return records, groups


def compare(path, datasets, methods, *, k=3, generate=None, workbench=False):
    # Hold a read lock on the live catalog only while copying it. Large local
    # inference runs can take minutes, during which imports should still work.
    with TemporaryDirectory() as temp:
        copy = Path(temp) / "snapshot.sqlite3"
        with library._snapshot(path) as src, closing(sqlite3.connect(copy)) as dst:
            src.backup(dst)
        return _compare(copy, datasets, methods, k, generate, workbench)


def _compare(path, datasets, methods, k, generate, workbench):
    with library._snapshot(path) as db:
        cases, groups = load_cases(db, datasets, k)
        report = dict(settings=library._settings(db), k=k, datasets=groups,
                      chunks=db.execute("SELECT count(*) FROM chunks").fetchone()[0],
                      documents=db.execute("SELECT count(*) FROM documents").fetchone()[0],
                      mode="workbench_single" if workbench else "local_qa" if generate else "retrieval",
                      methods={})
        for name, (search, split) in methods.items():
            rows = []
            for group, i, q, relevant, names, anchors, phrases in cases:
                started = perf_counter()
                parts = multisearch.split(q, k) if split else []
                hits, n = qa._context(db, q, multisearch.routed(search, parts), k, 1600)
                if generate:
                    plan = qa.prepare_parts(db, search, parts, hits, k, 1600) if workbench else None
                    try:
                        answer = qa.single(q, hits, n, generate, parts, plan=plan, focus=workbench)
                    except (qa.GenerationError, TimeoutError, ConnectionError):
                        answer = dict(status="error", citations=[])
                ms = round((perf_counter() - started) * 1000, 3)
                ranked = [f"{names[h['sha256']]}#{h['page']}" for h in hits]
                row = dict(group=group, number=i, positive=bool(relevant), ms=ms,
                           ndcg=ndcg(relevant, ranked, k), **evaluation.score(relevant, ranked))
                if generate:
                    score = qa_evaluation._score(answer, names, relevant, phrases)
                    for key in ("outcome", "full_coverage", "exact_pages", "all_phrases"):
                        if key in score:
                            row[key] = score[key]
                    candidates = hits + ([g[0] for g in plan["groups"] if g] if plan else [])
                    row.update(audit(answer, candidates, names, relevant, anchors))
                rows.append(row)
            report["methods"][name] = dict(
                total=summary(rows), groups=[summary([r for r in rows if r["group"] == group])
                                            for group in range(1, len(groups) + 1)], cases=rows)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--datasets", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("-k", type=int, default=3)
    parser.add_argument("--workbench", action="store_true", help="Include local single-turn checks and retries")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--models", type=Path, help="Include encoder and reranker under this folder")
    mode.add_argument("--llm", type=Path, help="Audit local BM25 answers with this GGUF model")
    args = parser.parse_args()
    if args.workbench and not args.llm:
        parser.error("--workbench 需要同时指定 --llm")
    if args.out.suffix.lower() != ".json" or args.out.resolve() in [p.resolve() for p in [*args.datasets, args.db]]:
        parser.error("请指定独立的 JSON 报告路径")
    methods = {"BM25+split": (search_index, True)}
    if not args.llm:
        methods.update({"BM25": (search_index, False), "BM25+split+expand": (multisearch.expanded_search, True)})
    if args.models:
        vector = VectorSearch(LocalEncoder(args.models / "encoder"))
        scorer = LocalReranker(args.models / "reranker")
        methods.update({"Vector+split": (vector, True), "RRF+split": (HybridSearch(vector, 10), True),
                        "RRF+rerank+split": (HybridSearch(vector, 10, reranker=scorer), True)})
    report = compare(args.db, args.datasets, methods, k=args.k,
                     generate=qa.LocalChat(args.llm) if args.llm else None, workbench=args.workbench)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    for name, results in report["methods"].items():
        print(name, results["total"])


if __name__ == "__main__":
    main()
