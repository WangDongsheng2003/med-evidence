# MedEvidence

本地检索影像研究手册，按页核对引用。输入中英文关键词后，命令行返回候选片段、物理页码和证据 ID。通过 ID 可以查看原文与页内字符位置。

## 快速体验

使用 Python 3.11 或更高版本，需启用 SQLite FTS5。在仓库根目录执行以下命令。

```powershell
python -m med_evidence compare
python -m pip install ".[pdf]"
python -m med_evidence search examples/manual.pdf "像素间距" -k 1
```

第一条命令只使用标准库，在四段合成文本上对比两种切词方式。后两条命令安装 PDF 解析依赖并搜索[三页示例手册](examples/manual.pdf)。查询“像素间距”应首先返回第 2 页。要查看原文，在 PowerShell 里运行下列两行。

```powershell
$result = python -m med_evidence search examples/manual.pdf "像素间距" -k 1 | ConvertFrom-Json
python -m med_evidence open examples/manual.pdf $result.hits[0].evidence_id
```

| 查询词 | 预期页码 | 核对内容 |
| --- | --- | --- |
| 测量输出字段 | 1 | 面积换算示例 |
| PixelSpacing | 2 | 缺少间距时的输出 |
| 图像尺寸不匹配 | 3 | 掩膜尺寸与源图像不一致 |

## 检索与回读

1. 逐页提取 PDF 文本。默认每段最多 400 个字符，相邻片段不重叠，优先选取后半段的句末或换行。物理页码从 1 开始。
2. 查询和文档使用相同的 Unicode 规范化规则。保留英文数字词，将连续汉字拆为相邻双字词。例如“像素间距”产生“像素”“素间”“间距”。
3. 在内存中创建 FTS5 全文索引，使用内置 BM25 排序。返回分数取负后越大越靠前，只用于比较同一次查询中的片段。
4. 证据 ID 绑定文件哈希前缀、页码、原文区间和片段摘要。文件内容更新后需重新检索。字符位置以提取出的页内文本为准，从 0 起算，左闭右开。

## 调整片段长度和重叠

搜索和回读都会从文件重建索引。两次命令请使用相同的切分参数，否则旧证据 ID 可能无法定位。示例手册每页不足 400 个字符，可以缩小窗口观察同一页的多个片段。

```powershell
$result = python -m med_evidence search examples/manual.pdf "像素间距" --chunk-size 60 --overlap 10 -k 1 | ConvertFrom-Json
python -m med_evidence open examples/manual.pdf $result.hits[0].evidence_id --chunk-size 60 --overlap 10
```

`--chunk-size` 是每个片段的字符上限，重叠部分计入其中。`--overlap` 是页内相邻片段最多共享的字符数，必须满足 `0 <= overlap < chunk_size`。遇到短句或小数边界时，实际重叠可能更少。片段不会跨页。

例如将“请核对像素间距是否有效。”按 6 字符切分时，“间”和“距”会被分开。重叠 1 字符后，下一段以“间距”开头，双字词检索即可命中。过高的重叠会增加索引大小和重复命中。

## 测试与限制

```powershell
python -m unittest discover -s tests -v
```

仅处理本地可信、未加密的文本型 PDF，单文件上限 24 MiB 或 500 页。空文本页在 pages_without_text 中列出，暂不支持 OCR。当前版本每次运行都会重建内存索引。单字中文查询、同义改写和复杂版面可能影响命中结果。

示例手册为自编软件测试材料。复现示例文件可安装可选依赖 `.[fixtures]`，然后运行 `python examples/make_manual.py`。
