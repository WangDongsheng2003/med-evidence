"""Optional local embeddings and exact cosine retrieval for small collections."""
from array import array
from heapq import nlargest
from math import hypot, isfinite
from operator import mul
from pathlib import Path
import sys

from .index import Match, validate_query
from .inference import LocalEncoder as LocalEncoder  # Preserve the original import path.
from .library import _snapshot


def _unit(values):
    length = hypot(*values)
    if not isfinite(length) or not length:
        raise ValueError("向量必须非空、有限且长度非零")
    return array("f", (v / length for v in values))


def _little_endian(vector):
    if sys.byteorder != "little":
        vector.byteswap()
    return vector


def embed(path: Path, encoder) -> dict:
    """Populate missing vectors atomically. Store one encoder version per chunk."""
    with _snapshot(path, mode="rw") as db:
        return embed_snapshot(db, encoder)


def embed_snapshot(db, encoder):
    """Update vectors inside the caller's transaction, including new PDF chunks."""
    encoded = reused = 0
    dimension = None
    db.execute("""CREATE TABLE IF NOT EXISTS embeddings(
        chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
        model TEXT NOT NULL, vector BLOB NOT NULL)""")
    rows = db.execute("SELECT id, text FROM chunks ORDER BY id")
    for chunk_id, text in rows:
        prior = db.execute("SELECT length(vector) FROM embeddings WHERE chunk_id=? AND model=?",
                           (chunk_id, encoder.key)).fetchone()
        if prior:
            width = prior[0] // 4
            reused += 1
        else:
            vector = _unit(encoder.encode(text))
            width = len(vector)
            db.execute("INSERT OR REPLACE INTO embeddings VALUES (?, ?, ?)",
                       (chunk_id, encoder.key, _little_endian(vector).tobytes()))
            encoded += 1
        if not width or dimension not in (None, width):
            raise ValueError("片段向量维度不一致")
        dimension = width
    return dict(model=encoder.key, dimension=dimension, encoded=encoded, reused=reused)


class VectorSearch:
    def __init__(self, encoder, min_score=None):
        if min_score is not None and not -1 <= min_score <= 1:
            raise ValueError("相似度阈值应在 -1 到 1 之间")
        self.encoder = encoder
        self.min_score = min_score

    def __call__(self, db, query, k, *, scope=None):
        validate_query(query, k)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='embeddings'").fetchone():
            raise ValueError("缺少向量索引，请先执行 embed")
        target = _unit(self.encoder.encode(query))
        sql = """SELECT c.ref, e.vector FROM chunks c LEFT JOIN embeddings e
                 ON e.chunk_id=c.id AND e.model=?"""
        params = [self.encoder.key]
        if scope is not None:
            sql += " WHERE c.hash IN (SELECT value FROM json_each(?))"
            params.append(scope)
        rows = db.execute(sql + " ORDER BY c.id", params)

        def matches():
            for ref, blob in rows:
                if blob is None:
                    raise ValueError("向量索引不完整或模型已变更，请重新执行 embed")
                if len(blob) != 4 * len(target):
                    raise ValueError("查询和片段向量维度不一致")
                vector = _little_endian(array("f", blob))
                score = sum(map(mul, target, vector))
                if not isfinite(score):
                    raise ValueError("索引包含无效向量")
                score = max(-1.0, min(1.0, score))
                if self.min_score is None or score >= self.min_score:
                    yield Match(ref, score)

        return nlargest(k, matches(), key=lambda hit: hit.score)
