"""Bounded, local retrieval for compound questions. Keep the original prompt intact."""
from itertools import zip_longest
import re

from .index import search_index, terms, validate_query


def expanded_search(db, query, k, *, scope=None):
    """Keep the original first hit, then fill from alternate wording and distinct pages."""
    from .planning import rewrite

    validate_query(query, k)
    depth = min(20, k * 3)
    base = search_index(db, query, depth, scope=scope)
    alternative = rewrite(re.sub(r"^(?:麻烦你|请帮我|请问|帮我)(?:查一下|检索一下)?\s*", "", query))
    routes = [base]
    if alternative.strip() and alternative != query:
        routes.append(search_index(db, alternative, depth, scope=scope))
    seen, pages = set(), set()
    chosen, extra = [], []
    for row in zip_longest(*routes):
        for hit in row:
            if hit is None or hit.key in seen:
                continue
            seen.add(hit.key)
            page = tuple(db.execute("SELECT hash, page FROM chunks WHERE ref=?", (hit.key,)).fetchone())
            (extra if page in pages else chosen).append(hit)
            pages.add(page)
            if len(chosen) == k:
                return chosen
    return (chosen + extra)[:k]

_ASK = re.compile(r"什么|多少|哪些|哪[一几]|何|是否|怎样|能否|几次|怎么|了吗")
_BOUNDARY = re.compile(
    r"[?？;；]+|[，,]\s*以及|、|"
    r"(?:,\s*(?:and\s+)?|\s+and\s+|\.\s+)(?=(?:for\s+)?(?:what|where|when|which|how|why|whom)\b)", re.I)
_LIST = re.compile(r",\s+|\s+and\s+", re.I)


def split(question, k):
    """Only split explicit questions or lists. Do not truncate longer lists."""
    if k < 2:
        return []
    text = question.strip().rstrip("？?。；;")
    # Leading English context belongs with the first clause.
    clauses = _BOUNDARY.split(text)
    if len(clauses) > 1 and not re.search(r"\b(?:what|where|when|which|how|why)\b", clauses[0], re.I) and re.match(
            r"^(?:in|under|during|according to)\b", clauses[0], re.I):
        clauses[:2] = [clauses[0] + ", " + clauses[1]]
    parts = []
    for clause in clauses:
        pair = clause.split("，")
        if len(pair) == 2 and all(_ASK.search(p) for p in pair):
            parts.extend(pair)
        elif "分别" in clause and clause.count("和") == 1:
            parts.extend(clause.split("和"))
        elif len(clauses) == 1 and re.search(r"\b(?:what|which)\b", clause, re.I) and re.search(
                r"\b(?:are|were)\s+(?:specified|listed|reported|mentioned|included)\b", clause, re.I):
            # A three-item list without repeated question words.
            prefix, sep, rest = clause.partition(", ")
            if sep and re.match(r"^(in|under|according to)\b", prefix, re.I):
                clause = rest
            items = _LIST.split(clause)
            parts.extend(items if len(items) == 3 else [clause])
        else:
            parts.append(clause)
    parts = [p.strip(" ,，") for p in parts]
    if not 2 <= len(parts) <= min(3, k) or len({p.casefold() for p in parts}) != len(parts):
        return []
    if any(len(set(terms(p))) < 2 for p in parts):
        return []
    return parts


def routed(search, parts):
    """Interleave same-scope ranks, preferring distinct pages for spare slots."""
    if not parts:
        return search

    def combined(db, question, k):
        routes = [list(search(db, q, k)) for q in [*parts, question]]
        seen, pages = set(), set()
        chosen, deferred = [], []
        for rank, row in enumerate(zip_longest(*routes)):
            for route, match in enumerate(row):
                if match is None or match.key in seen:
                    continue
                seen.add(match.key)
                page = tuple(db.execute("SELECT hash, page FROM chunks WHERE ref=?",
                                        (match.key,)).fetchone())
                # Two subquestions can need different passages on the very same page.
                if page in pages and (rank or route == len(parts) or getattr(search, "one_per_page", False)):
                    deferred.append(match)
                    continue
                pages.add(page)
                chosen.append(match)
                if len(chosen) == k:
                    return chosen
        if not getattr(search, "one_per_page", False):
            chosen.extend(deferred[:k - len(chosen)])
        return chosen

    return combined
