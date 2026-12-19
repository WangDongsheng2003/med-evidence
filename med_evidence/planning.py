"""Bounded query decomposition and lexical retries for the read-only agent."""
from itertools import zip_longest
import re

from . import library, qa
from .index import terms

# Match entire ASCII identifiers, not the "mask" substring of "mask_id" or "unmask".
_ALIAS = re.compile(r"(?<![a-z0-9_])mask(?![a-z0-9_])|" +
                    "|".join(re.escape(t) for t in qa._ALIASES if not t.isascii()), re.I | re.ASCII)
_BREAK = re.compile(r"[?？;；]+|[，,]\s*(?=何时|怎样|如何|为什么|是否|能否|哪些|哪里|怎么)")
_PARALLEL = re.compile(r"(.+?)(?:或者|或)(.+?)(?:时)?分别(怎么办|如何处理|怎么处理)")


def rewrite(text):
    """Only replace known terms. Keep numbers, units, negations and the original intent."""
    return _ALIAS.sub(lambda m: qa._ALIASES[m.group().lower()], text)


def split(question):
    text = question.strip().rstrip("？?。；;")
    parallel = _PARALLEL.fullmatch(text) if text.count("或") == 1 and not _BREAK.search(text) else None
    if parallel:
        left, right, action = parallel.groups()
        parts = [left + action, right + action]
    else:
        parts = [p.strip() for p in _BREAK.split(text)]
        if len(parts) != 2 or "分别" in text:
            return []
        if not re.search(r"[?？;；]", text) and not re.search(
            r"何时|怎样|如何|为什么|是否|能否|哪些|哪里|怎么|什么|多少|吗", parts[0]
        ):
            return []
    if not all(set(terms(p)) for p in parts):
        return []
    if rewrite(parts[0]).casefold() == rewrite(parts[1]).casefold():
        return []
    return parts


def _weak(question, hits):
    tokens = set(terms(question))
    shared = tokens.intersection(t for hit in hits for t in terms(hit["snippet"]))
    return not hits or len(shared) < min(2, len(tokens))


def _merge(groups, k, one_per_page):
    # Interleave ranks, never compare scores from different queries.
    by_key = {}
    pages = set()
    for row in zip_longest(*groups):
        for hit in row:
            if hit is None or hit["evidence_id"] in by_key:
                continue
            page = (tuple(hit["sources"]), hit["page"])
            if one_per_page and page in pages:
                continue
            pages.add(page)
            by_key[hit["evidence_id"]] = hit
            if len(by_key) == k:
                return list(by_key.values())
    return list(by_key.values())


def retrieve(path, question, k, search, max_steps):
    """Spend at most three search steps, leaving room for a read and a final decision."""
    parts = split(question)
    trace = []
    groups = []
    with library._snapshot(path) as db:
        def lookup(query, kind):
            hits = library._hits(db, query, k, search)
            trace.append(dict(tool="search", kind=kind, query=query, found=len(hits)))
            groups.append(hits)

        lookup(question, "original")
        if parts:
            extra = [rewrite(p) for p in parts]
            kind = "subquestion"
        elif _weak(question, groups[0]):
            extra = [rewrite(question)]
            kind = "rewrite"
        else:
            extra = []
            kind = None
        extra = [q for q in dict.fromkeys(extra) if q.casefold() != question.strip().casefold()]
        # Skip a split as a unit if the remaining budget cannot cover both sides.
        if extra and len(extra) + 3 > max_steps:
            trace[0]["skipped"] = "step_budget"
        else:
            for query in extra:
                lookup(query, kind)

    hits = _merge(groups[1:] + groups[:1], k, getattr(search, "one_per_page", False))
    routes = {}
    for step, group in enumerate(groups, 1):
        for hit in group:
            routes.setdefault(hit["evidence_id"], set()).add(step)
    for hit in hits:
        hit["via"] = sorted(routes[hit["evidence_id"]])
    return hits, trace, parts


def missing_parts(parts, citations, policy):
    """Check word coverage, not semantic entailment. Common terms alone cannot cover both."""
    if not parts:
        return []
    covered = set().union(*(qa._tokens(c["text"], policy) for c in citations))
    tokens = [qa._tokens(p, policy) for p in parts]
    common = tokens[0] & tokens[1]
    return [i for i, words in enumerate(tokens, 1) if (words - common or words).isdisjoint(covered)]
