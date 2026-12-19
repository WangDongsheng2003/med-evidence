"""Evaluate the pages covered by the first K ranked chunks of one snapshot."""
import json
from pathlib import Path
from statistics import mean

from .index import search_index, validate_query
from .library import _settings, _snapshot


def score(relevant: set[str], ranked: list[str]) -> dict:
    """Keep original ranks. Multiple chunks on a page cover that page only once."""
    if not relevant:
        return {"empty": not ranked}
    first = next((i for i, page in enumerate(ranked, 1) if page in relevant), None)
    return dict(hit=int(first is not None), recall=len(relevant.intersection(ranked)) / len(relevant),
                first_rank=first, rr=1 / first if first else 0)


def _average(rows, field):
    return round(mean(row[field] for row in rows), 6) if rows else None


def _validate_documents(db, documents):
    sources = dict(db.execute("SELECT name, hash FROM sources"))
    if not isinstance(documents, dict) or not documents:
        raise ValueError("documents 必须按文件名列出文档和 SHA-256")
    for name, digest in documents.items():
        if name not in sources or sources[name] != digest:
            raise ValueError(f"索引缺少文档或 SHA-256 不一致：{name}")
    names = {digest: name for name, digest in documents.items()}
    if len(names) != len(documents) or names.keys() != set(sources.values()):
        raise ValueError("请为索引中的每份独立内容指定一个文件名")
    return names


def _labels(db, documents, labels, number):
    if not isinstance(labels, dict):
        raise ValueError(f"第 {number} 题缺少有效的 relevant，无答案请填空对象")
    relevant = set()
    for name, pages in labels.items():
        if name not in documents or not isinstance(pages, list) or not pages:
            raise ValueError(f"第 {number} 题的文档或页码列表无效")
        for page in pages:
            if type(page) is not int or not 1 <= page <= 500:
                raise ValueError(f"第 {number} 题的页码无效")
            if not db.execute("SELECT 1 FROM chunks WHERE hash = ? AND page = ? LIMIT 1",
                              (documents[name], page)).fetchone():
                raise ValueError(f"第 {number} 题标注页没有索引片段：{name}#{page}")
            relevant.add(f"{name}#{page}")
    return relevant


def _dataset(db, dataset, k):
    data = json.loads(dataset.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list) or not data["cases"]:
        raise ValueError("cases 必须是非空问题列表")
    documents = data.get("documents")
    names = _validate_documents(db, documents)
    seen = set()
    cases = []
    for number, case in enumerate(data["cases"], 1):
        if not isinstance(case, dict) or not isinstance(case.get("query"), str):
            raise ValueError(f"第 {number} 题缺少有效的 query")
        query = case["query"].strip()
        validate_query(query, k)
        if query in seen:
            raise ValueError(f"第 {number} 题重复")
        seen.add(query)
        relevant = _labels(db, documents, case.get("relevant"), number)
        cases.append((query, relevant, case.get("phrases", [])))
    return dict(k=k, **_settings(db), documents=documents), names, cases


def load_report(path: Path, report: Path) -> dict:
    """A trusted, server-configured report is usable only with its original index."""
    data = json.loads(report.read_text(encoding="utf-8-sig"))
    with _snapshot(path) as db:
        _validate_documents(db, data["documents"])
        if data["settings"] != _settings(db) or data["version"] != 1:
            raise ValueError("评测配置不一致")
    if not data["cases"] or not data["retrieval"] or not data["local"]:
        raise ValueError("缺少评测数据")
    return {field: data[field] for field in
            ("dataset", "documents", "k", "retrieval", "local", "cases")}


def evaluate(path: Path, dataset: Path, k: int = 3, *, search=search_index) -> dict:
    results = []
    with _snapshot(path) as db:
        metadata, names, cases = _dataset(db, dataset, k)
        for query, relevant, _ in cases:
            ranked = []
            for match in search(db, query, k):
                digest, page = db.execute("SELECT hash, page FROM chunks WHERE ref = ?",
                                          (match.key,)).fetchone()
                ranked.append(f"{names[digest]}#{page}")
            results.append(dict(query=query, relevant=sorted(relevant), ranked=ranked,
                                **score(relevant, ranked)))

    positives = [row for row in results if row["relevant"]]
    negatives = [row for row in results if not row["relevant"]]
    metrics = dict(hit_at_k=_average(positives, "hit"), recall_at_k=_average(positives, "recall"),
                   mrr_at_k=_average(positives, "rr"), empty_rate=_average(negatives, "empty"))
    return dict(**metadata,
                answerable=len(positives), unanswerable=len(negatives),
                metrics=metrics, cases=results)
