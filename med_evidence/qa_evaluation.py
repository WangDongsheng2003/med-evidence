"""Compare answer policies on identical evidence and model selections."""
from collections import Counter
from pathlib import Path

from .evaluation import _average, _dataset
from .index import search_index
from .library import _snapshot
from .qa import POLICIES, _context, _decide


def _normalize(text):
    return " ".join(text.split())


def _phrases(items, relevant, number):
    if not isinstance(items, list) or (items and not relevant) or any(
        not isinstance(p, str) or not p.strip() for p in items
    ):
        raise ValueError(f"第 {number} 题的 phrases 只能包含非空短语，无答案题请留空")
    return list(dict.fromkeys(_normalize(p) for p in items))


def _score(result, names, relevant, phrases):
    citations = result["citations"]
    pages = {f"{names[c['sha256']]}#{c['page']}" for c in citations}
    reason = result.get("reason")
    if result["status"] == "answered":
        outcome = "answered" if relevant else "false_answer"
    elif reason in ("no_hits", "insufficient_evidence", "weak_overlap", "unsupported_intent",
                   "missing_focus", "missing_value", "partial_evidence",
                   "missing_attribute", "missing_relation"):
        outcome = "false_refusal" if relevant else "correct_refusal"
    else:
        # Neither malformed output nor an exhausted context budget is a valid refusal.
        outcome = "error"
    row = dict(outcome=outcome, reason=reason, cited=sorted(pages),
               evidence_ids=[c["evidence_id"] for c in citations])
    if relevant:
        row.update(full_coverage=relevant <= pages, exact_pages=relevant == pages)
    if phrases:
        texts = [_normalize(c["text"]) for c in citations]
        row["missing_phrases"] = [p for p in phrases if not any(p in text for text in texts)]
        row["all_phrases"] = not row["missing_phrases"]
    return row


def _summary(rows):
    counts = Counter(row["outcome"] for row in rows)
    positives = [r for r in rows if "full_coverage" in r]
    negatives = len(rows) - len(positives)
    labeled = [r for r in rows if "all_phrases" in r]
    return dict(
        answered=counts["answered"], false_refusals=counts["false_refusal"],
        correct_refusals=counts["correct_refusal"], false_answers=counts["false_answer"],
        errors=counts["error"],
        full_coverage_rate=_average(positives, "full_coverage"),
        exact_pages_rate=_average(positives, "exact_pages"),
        phrase_cases=len(labeled), all_phrases_rate=_average(labeled, "all_phrases"),
        refusal_rate=round(counts["correct_refusal"] / negatives, 6) if negatives else None,
    )


def evaluate_qa(path: Path, dataset: Path, generate, *, k=3, search=search_index,
                context_chars=1600):
    """Collect every question in one snapshot, then release it before generation."""
    if not callable(generate):
        raise ValueError("问答评测需要生成模型")
    prepared = []
    with _snapshot(path) as db:
        meta, names, cases = _dataset(db, dataset, k)
        for number, (question, relevant, labels) in enumerate(cases, 1):
            phrases = _phrases(labels, relevant, number)
            evidence, retrieved = _context(db, question, search, k, context_chars)
            prepared.append((question, relevant, phrases, evidence, retrieved))

    rows = []
    for question, relevant, phrases, evidence, retrieved in prepared:
        answers = _decide(question, evidence, retrieved, generate, POLICIES)
        scores = {p: _score(result, names, relevant, phrases) for p, result in answers.items()}
        rows.append(dict(query=question, relevant=sorted(relevant), retrieved=retrieved,
                         included=len(evidence), policies=scores))
    metrics = {p: _summary([row["policies"][p] for row in rows]) for p in POLICIES}
    positives = sum(bool(row["relevant"]) for row in rows)
    return dict(**meta, context_chars=context_chars, answerable=positives,
                unanswerable=len(rows) - positives, metrics=metrics, cases=rows)
