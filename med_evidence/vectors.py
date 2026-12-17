"""Optional local embeddings and exact cosine retrieval for small collections."""
from array import array
from hashlib import file_digest, sha256
from heapq import nlargest
from math import hypot, isfinite
from operator import mul
from pathlib import Path
import sys

from .index import Match, validate_query
from .library import _snapshot


class LocalEncoder:
    """A self-contained ONNX transformer with first-token pooling."""

    def __init__(self, folder: Path):
        model, tokenizer = folder / "model.onnx", folder / "tokenizer.json"
        if not model.is_file() or not tokenizer.is_file():
            raise ValueError("模型目录需要 model.onnx 和 tokenizer.json")
        try:
            import numpy
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise ValueError('请安装本地向量依赖：python -m pip install ".[vector]"') from exc

        fingerprint = sha256(b"cls-512-l2-v1")
        for path in (model, tokenizer):
            with path.open("rb") as stream:
                fingerprint.update(file_digest(stream, "sha256").digest())
        self.key = fingerprint.hexdigest()
        self.np = numpy
        try:
            self.tokenizer = Tokenizer.from_file(str(tokenizer))
            self.tokenizer.no_truncation()
            self.tokenizer.no_padding()
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            self.session = ort.InferenceSession(str(model), sess_options=opts,
                                                providers=["CPUExecutionProvider"])
        except Exception as exc:
            raise ValueError("本地模型或分词器加载失败，请检查文件和运行环境") from exc
        inputs = {item.name: item.type for item in self.session.get_inputs()}
        required = {"input_ids", "attention_mask"}
        if (not required <= inputs.keys() <= required | {"token_type_ids"}
                or set(inputs.values()) != {"tensor(int64)"}):
            raise ValueError("模型输入应为 int64 的 input_ids、attention_mask 和可选 token_type_ids")
        self.inputs = inputs

    def encode(self, text):
        tokens = self.tokenizer.encode(text)
        if not 1 <= len(tokens.ids) <= 512:
            raise ValueError("编码长度需要在 1 至 512 个 token 之间，请缩短查询或减小片段长度")
        values = dict(input_ids=tokens.ids, attention_mask=tokens.attention_mask,
                      token_type_ids=tokens.type_ids)
        feed = {key: self.np.asarray([values[key]], dtype=self.np.int64) for key in self.inputs}
        try:
            output = self.session.run(None, feed)[0]
        except Exception as exc:
            raise ValueError("向量推理失败，请检查模型与分词器是否匹配") from exc
        if output.ndim != 3 or output.shape[:2] != (1, len(tokens.ids)):
            raise ValueError("模型第一项输出应包含每个 token 的隐藏状态")
        return output[0, 0].tolist()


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
    encoded = reused = 0
    dimension = None
    with _snapshot(path, mode="rw") as db:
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

    def __call__(self, db, query, k):
        validate_query(query, k)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='embeddings'").fetchone():
            raise ValueError("缺少向量索引，请先执行 embed")
        target = _unit(self.encoder.encode(query))
        rows = db.execute("""SELECT c.ref, e.vector FROM chunks c LEFT JOIN embeddings e
                             ON e.chunk_id=c.id AND e.model=? ORDER BY c.id""", (self.encoder.key,))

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
