"""Shared local ONNX inference for single texts and query-passage pairs."""
from hashlib import file_digest, sha256
from math import isfinite
from pathlib import Path


class _LocalTransformer:
    def __init__(self, folder: Path, signature: bytes):
        model, tokenizer = folder / "model.onnx", folder / "tokenizer.json"
        if not model.is_file() or not tokenizer.is_file():
            raise ValueError("模型目录需要 model.onnx 和 tokenizer.json")
        try:
            import numpy
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise ValueError('请安装本地模型依赖：python -m pip install ".[vector]"') from exc

        fingerprint = sha256(signature)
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

    def _predict(self, text, pair=None):
        try:
            tokens = self.tokenizer.encode(text, pair)
        except Exception as exc:
            raise ValueError("分词失败，请检查分词器及其文本对设置") from exc
        if not 1 <= len(tokens.ids) <= 512:
            raise ValueError("编码长度需要在 1 至 512 个 token 之间，请缩短查询或减小片段长度")
        values = dict(input_ids=tokens.ids, attention_mask=tokens.attention_mask,
                      token_type_ids=tokens.type_ids)
        feed = {key: self.np.asarray([values[key]], dtype=self.np.int64) for key in self.inputs}
        try:
            output = self.session.run(None, feed)[0]
        except Exception as exc:
            raise ValueError("模型推理失败，请检查模型与分词器是否匹配") from exc
        return output, len(tokens.ids)


class LocalEncoder(_LocalTransformer):
    """Use the first token to represent one text."""

    def __init__(self, folder: Path):
        super().__init__(folder, b"cls-512-l2-v1")

    def encode(self, text):
        output, length = self._predict(text)
        if output.ndim != 3 or output.shape[:2] != (1, length):
            raise ValueError("模型第一项输出应包含每个 token 的隐藏状态")
        return output[0, 0].tolist()


class LocalReranker(_LocalTransformer):
    """Score a query and a passage together with a single-logit cross-encoder."""

    def __init__(self, folder: Path):
        super().__init__(folder, b"pair-512-logit-v1")

    def score(self, query, passage):
        output, _ = self._predict(query, passage)
        if output.shape not in ((1,), (1, 1)):
            raise ValueError("重排序模型应为每个问题与片段对输出一个相关性分数")
        value = float(output.item())
        if not isfinite(value):
            raise ValueError("重排序模型返回了无效分数")
        return value
