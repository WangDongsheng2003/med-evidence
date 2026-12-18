# 如何判断检索和回答是否有效

[返回工作台](../README.md) · [主评测集](../examples/evaluation.json) · [补充题](../examples/qa_challenge.json)

## 哪一步改变了结果

固定一份三页合成手册，按页切成 18 个片段。每段最多 60 个字符，最多重叠 10 个字符。第一组有 12 道可回答题、3 道无答案题。按每道题分别计算，再对该类题取平均。样例参与过调试，结果只描述这次回归测试。

| 检索配置 | Hit@3 | 页级 Recall@3 | MRR@3 | 无答案题返回空列表 |
| --- | ---: | ---: | ---: | ---: |
| BM25 | 11/12 | 87.50% | 0.8611 | 2/3 |
| BM25 + 向量检索，RRF 融合 | 12/12 | 95.83% | 0.9444 | 2/3 |
| RRF + 每页保留一条 | 12/12 | 100% | 0.9583 | 2/3 |
| RRF + 交叉编码重排 | 12/12 | 100% | 1.0000 | 2/3 |

**第 12 题解释了融合的变化。** “蒙版与原片长宽不符该怎么办”使用了手册以外的表达。BM25 前三条漏掉了第 3 页，融合后命中。这一题占 12 道题中的一题，因此宏平均页级召回率增加了约 8.33 个百分点。

**第 8 题解释了两个满分的差别。** 问“哪些异常情况会导致不能换算面积”需要第 2、3 页。下列数字是片段所在的物理页码。

| 方法 | 前三条所在页 | 相关页覆盖 | 首条相关片段排名 |
| --- | --- | --- | --- |
| RRF | 1、1、3 | 1/2 | 3 |
| 每页保留一条 | 1、3、2 | 2/2 | 2 |
| 交叉编码重排 | 3、2、1 | 2/2 | 1 |

每页保留一条也能补齐第 2 页。在只有三页的手册上，取三条并限制每页一条，很容易覆盖全部页面。若同页有多个互补片段，这种限制可能丢信息。重排改善了本题首条相关片段的位置，代价是对候选逐条推理。

## 检索到正确页后，答案仍可能出错

用融合加重排的前三条做抽取式问答，证据预算 1,600 字符。对每个问题只生成一次证据选择，再用不同规则校验同一份选择。以下数据来自默认严格规则。

| 题组 | 引用覆盖所有标注页 | 引用页集合完全一致 | 关键短语齐全 | 正确拒答 |
| --- | ---: | ---: | ---: | ---: |
| 主评测集 | 11/12 | 7/12 | 11/12 | 3/3 |
| 补充题 | 4/4 | 2/4 | 4/4 | 2/4 |

补充题仍然使用同一份手册。第 7 题问“如何在软件中编辑像素间距”，手册仅要求核对间距。系统找到词语相近的原文，却没有识别出问题需要编辑步骤。严格规则下，补充题的四道无答案题仍有两道误答。页面命中、引用范围和是否回答用户意图需要分开判断。

## 本机复现

在仓库根目录按 [向量检索说明](../README.md#可选的本地向量检索) 和 [问答说明](../README.md#使用本地模型做抽取式问答) 配置可选依赖与本地权重。仅复现 BM25 时只需 PDF 依赖。下面使用 PowerShell，新建独立评测索引，不修改工作台的会话库。

<details>
<summary>本次运行的依赖版本和文件摘要</summary>

PyMuPDF 2.2、onnxruntime 1.20.1、tokenizers 0.22.2、llama-cpp-python 0.3.18。可用 SHA-256 对照本地文件。

| 文件 | SHA-256 |
| --- | --- |
| encoder/model.onnx | `15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc` |
| encoder/tokenizer.json | `48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26` |
| reranker/model.onnx | `6e57207c62deb625b5751a376f32ac66109281b0d199a2aec09f2671e066acf5` |
| reranker/tokenizer.json | `3a56def25aa40facc030ea8b0b87f3688e4b3c39eb8b45d5702b3a1300fe2a20` |
| generator/model.gguf | `7671c0c304e6ce5a7fc577bcb12aba01e2c155cc2efd29b2213c95b18edaf6ed` |

</details>

```powershell
$db = "local/showcase.sqlite3"
python -m med_evidence sync examples --db $db --chunk-size 60 --overlap 10
python -m med_evidence evaluate examples/evaluation.json --db $db -k 3 --details

python -m med_evidence embed --db $db --model-dir local/encoder
$opts = @("--db", $db, "--model-dir", "local/encoder", "--min-score", "0.5", "--hybrid", "--candidates", "10", "-k", "3")
python -m med_evidence evaluate examples/evaluation.json @opts --details
python -m med_evidence evaluate examples/evaluation.json @opts --one-per-page --details
python -m med_evidence evaluate examples/evaluation.json @opts --rerank-dir local/reranker --details
python -m med_evidence evaluate-qa examples/evaluation.json @opts --rerank-dir local/reranker --details
python -m med_evidence evaluate-qa examples/qa_challenge.json @opts --rerank-dir local/reranker --details
```

本次向量维度为 512，向量余弦下限 0.5，两路各取最多 10 个候选，RRF 常数为 60。结果来自本机 Python 环境。默认 Docker 配置使用 BM25。更换分词器、权重、推理库或 PDF 文本提取版本可能影响结果。评测脚本会先核对语料摘要。详细计算见 [检索评测](../med_evidence/evaluation.py) 与 [问答评测](../med_evidence/qa_evaluation.py)。
