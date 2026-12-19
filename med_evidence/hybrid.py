"""Reciprocal rank fusion of keyword and vector matches from the same snapshot."""
from dataclasses import dataclass

from .index import Match, search_index, validate_query

RRF_CONSTANT = 60


@dataclass(frozen=True, slots=True)
class FusedMatch(Match):
    bm25_rank: int | None
    vector_rank: int | None


@dataclass(frozen=True, slots=True)
class RerankedMatch(FusedMatch):
    rrf_rank: int
    rrf_score: float


def _positions(matches):
    ranks = {}
    for rank, match in enumerate(matches, 1):
        ranks.setdefault(match.key, rank)
    return ranks


def fuse(bm25, vectors) -> list[FusedMatch]:
    """Count each evidence ID at most once per list, at its first rank."""
    lexical = _positions(bm25)
    semantic = _positions(vectors)
    results = []
    for key in lexical.keys() | semantic.keys():
        ranks = lexical.get(key), semantic.get(key)
        score = sum(1 / (RRF_CONSTANT + r) for r in ranks if r is not None)
        results.append(FusedMatch(key, score, *ranks))
    # Make exact ties deterministic, including reversed ranks across lists.
    return sorted(results, key=lambda m: (-m.score, m.bm25_rank or float("inf"), m.key))


def rerank(db, query, ranked, scorer):
    """Score the complete deduplicated pool. Keep RRF order for exact ties."""
    results = []
    for rank, match in enumerate(ranked, 1):
        text, = db.execute("SELECT text FROM chunks WHERE ref = ?", (match.key,)).fetchone()
        score = scorer.score(query, text)
        results.append(RerankedMatch(match.key, score, match.bm25_rank, match.vector_rank,
                                     rank, match.score))
    return sorted(results, key=lambda match: match.score, reverse=True)


class HybridSearch:
    def __init__(self, vector_search, candidates=None, *, one_per_page=False, reranker=None):
        if candidates is not None and (type(candidates) is not int or not 1 <= candidates <= 20):
            raise ValueError("每路候选数必须是 1 到 20 之间的整数")
        self.vector_search = vector_search
        self.candidates = candidates
        self.one_per_page = one_per_page
        self.reranker = reranker

    def depth(self, k):
        if self.candidates is None:
            return max(10, k)
        if self.candidates < k:
            raise ValueError("每路候选数不能小于最终返回数量 k")
        return self.candidates

    def __call__(self, db, query, k, *, scope=None):
        validate_query(query, k)
        depth = self.depth(k)
        options = {} if scope is None else {"scope": scope}
        lexical = search_index(db, query, depth, **options)
        vectors = self.vector_search(db, query, depth, **options)
        ranked = fuse(lexical, vectors)
        if self.reranker is not None:
            ranked = rerank(db, query, ranked, self.reranker)
        if not self.one_per_page:
            return ranked[:k]

        # Apply the page limit before taking top K so later pages can fill gaps.
        selected = {}
        for match in ranked:
            page = db.execute("SELECT hash, page FROM chunks WHERE ref = ?",
                              (match.key,)).fetchone()
            selected.setdefault(page, match)
            if len(selected) == k:
                break
        return list(selected.values())
