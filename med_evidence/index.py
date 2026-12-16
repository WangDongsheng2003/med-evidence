"""Rank normalized text with SQLite FTS5."""
import re
import sqlite3
import unicodedata
from dataclasses import dataclass

_RUNS = re.compile(r"(?P<han>[\u3400-\u4dbf\u4e00-\u9fff]+)|[a-z0-9]+")
_SCHEMA = "CREATE VIRTUAL TABLE passages USING fts5(ref UNINDEXED, terms)"


def terms(text: str, *, bilingual: bool = True):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    for match in _RUNS.finditer(normalized):
        word = match.group()
        if match.lastgroup == "han":
            if bilingual:
                yield from map("".join, zip(word, word[1:]))
        else:
            yield word


@dataclass(frozen=True, slots=True)
class Match:
    key: str
    score: float


class Index:
    """One memory database per document. The caller owns the lifetime."""

    def __init__(self, records, *, bilingual=True):
        self.bilingual = bilingual
        self.db = sqlite3.connect(":memory:")
        try:
            self.db.execute(_SCHEMA)
            rows = ((ref, " ".join(terms(text, bilingual=bilingual))) for ref, text in records)
            self.db.executemany("INSERT INTO passages(ref, terms) VALUES (?, ?)", rows)
            self.db.commit()
        except Exception:
            self.close()
            raise

    def close(self):
        self.db.close()

    def search(self, query: str, k: int = 5) -> list[Match]:
        if type(k) is not int or not 1 <= k <= 20:
            raise ValueError("k 必须是 1 到 20 之间的整数")
        if not isinstance(query, str) or not query.strip() or len(query) > 400:
            raise ValueError("请输入 1 至 400 个字符的查询")
        tokens = dict.fromkeys(terms(query, bilingual=self.bilingual))
        if not tokens:
            return []
        # Only quoted alphanumeric or Han tokens reach MATCH, never raw query syntax.
        expression = " OR ".join(f'"{word}"' for word in tokens)
        result = self.db.execute(
            """SELECT ref, -bm25(passages) AS score FROM passages
               WHERE passages MATCH ? ORDER BY score DESC, rowid ASC LIMIT ?""",
            (expression, k),
        )
        return [Match(*row) for row in result]
