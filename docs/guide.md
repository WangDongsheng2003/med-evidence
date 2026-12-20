# MedEvidence 使用手册

[项目首页](../README.md) · [Docker 部署](#用-docker-运行工作台) · [命令行](#快速体验) · [React 工作台](#react-工作台) · [文献管理](#本机文献管理) · [独立验证](#用新题做独立验证) · [FastAPI](#本地-fastapi-服务)

命令均在仓库根目录运行。PowerShell 示例使用 Windows 命令名，其他系统可将 `npm.cmd` 换成 `npm`。默认轻量版使用合成数据，模型相关功能需要自行准备兼容的本地权重。

## 用同一张图验证三种结果

首页默认示例为 256 × 256。要复现下表，请上传仓库中的 [32 × 32 测试掩膜](../examples/mask.png)，每次更改参数后点击「开始测量」。模型版可点击「查阅手册依据」，轻量版可在「知识检索」中直接搜索对应规则。

| 源图像高 × 宽 | 行、列间距 | 预期结果 | 可核对的规则 |
| --- | --- | --- | --- |
| 32 × 32 | 都留空 | 100 像素，面积未知 | 第 2 页，缺少像素间距 |
| 32 × 32 | 各 0.5 mm | 100 × 0.5 × 0.5 = 25 mm² | 第 1 页，面积换算公式 |
| 64 × 64 | 各 0.5 mm | 保留 100 像素，暂停换算 | 第 3 页，尺寸不匹配 |

<details>
<summary>查看第 2 页的实际回读结果</summary>

![按证据编号查看像素间距缺失规则的原文和字符位置](evidence.png)

</details>

## 代码导览

| 问题 | 实现 |
| --- | --- |
| 哪些值可以计算？ | [测量与规则核对](../med_evidence/measurement.py) 校验掩膜和几何参数，分别返回工具事实与手册依据 |
| 如何追溯到 PDF？ | [逐页切分](../med_evidence/manual.py) 保留页内偏移，[增量索引](../med_evidence/library.py) 按内容摘要复用文件 |
| 如何处理术语改写和跨页问题？ | [检索融合与重排](../med_evidence/hybrid.py) 合并词法与向量候选，[规划](../med_evidence/planning.py) 支持有限的双问题拆分 |
| 模型能访问什么？ | [只读 Agent](../med_evidence/agent.py) 约束可选编号、工具和步数，[独立推理进程](../med_evidence/timed_chat.py) 处理超时 |
| 如何从页面跟踪一次请求？ | 从 [React 请求封装](../web/src/client.js) 进入 [FastAPI 路由](../med_evidence/api.py)，用 [浏览器测试](../web/tests/browser.mjs) 重放完整操作 |

**使用边界**　示例为合成数据。支持二维掩膜，配置兼容模型后可生成候选掩膜。当前为本机单用户演示，不提供图像配准或临床诊断。

## 用 Docker 运行工作台

在仓库根目录使用 Docker Compose 和 Linux 容器。首次构建需要联网获取基础镜像及依赖，无需在宿主机安装 Python 或 Node.js。请选择一种配置启动，两种配置共用端口和数据卷。

**轻量版** 包含 React 页面、FastAPI、示例手册、关键词检索、证据回读和二维掩膜测量。未挂载模型时，依赖推理的问答不可用，测量仍可单独使用。

```powershell
docker compose up -d --build --wait
docker compose ps
```

**本地模型版** 额外安装 CPU 推理依赖。先自行准备兼容的 GGUF 指令模型，放在 `local/generator/model.gguf`。以下命令只读挂载这一个文件，不复制权重到镜像。文件不存在时挂载失败，先检查文件名和位置。两种配置均使用 BM25，向量检索与重排可按后文的本地命令运行。

```powershell
docker compose -f compose.yaml -f compose.model.yaml up -d --build --wait
```

浏览器打开 `http://127.0.0.1:8023/`。端口被占用时先在 PowerShell 设置 `$env:MED_PORT = "8025"`，再执行启动命令并改用对应地址。服务仅发布到本机回环地址。单用户演示没有登录校验，请仅使用合成数据。

| 位置 | 用途 |
| --- | --- |
| `/app` | 只读应用、编译后的页面和自编示例手册。Node.js 只用于构建 |
| `/data` | 命名卷 `demo-data`，保存示例索引及会话数据库。启动时以 60 字符、重叠 10 字符增量同步内置手册 |
| `/models/model.gguf` | 模型版只读绑定挂载。宿主机模型由使用者管理 |
| `/tmp` | 96 MiB 临时空间，容器停止后内容丢弃 |

查看状态可用 `docker compose ps` 和 `docker compose logs --tail 50 workbench`。健康检查验证服务响应与索引文件存在性。首次问答时才加载模型。容器使用独立的索引和会话，不会读取本机已有的 SQLite 文件。正常停止使用 `docker compose down`，保留命名卷。重启时使用对应版本的启动命令，镜像未改动可省略 `--build`。不要加 `-v`，该选项会删除卷内会话。

**验证部署**　在装有 `.[test]` 的 Python 环境中执行以下命令。检查脚本会从网页入口读取示例图，检索并回读第 2 页，再分别验证间距缺失、尺寸不一致和面积换算三种情况。最后替换容器并回读指定会话。模型版使用相同流程，每条 Python 命令加 `--model`，每条 Compose 命令都带上两个配置文件。

```powershell
python deploy/check.py --session demo-check
docker compose up -d --no-build --force-recreate --wait
python deploy/check.py --session demo-check --resume
```

## 快速体验

使用 Python 3.11 或更高版本，需启用 SQLite FTS5。在仓库根目录执行以下命令。

```powershell
python -m med_evidence compare
python -m pip install ".[pdf]"
python -m med_evidence search examples/manual.pdf "像素间距" -k 1
```

第一条命令只使用标准库，在四段合成文本上对比两种切词方式。后两条命令安装 PDF 解析依赖并搜索[三页示例手册](../examples/manual.pdf)。查询“像素间距”应首先返回第 2 页。要查看原文，在 PowerShell 里运行下列两行。

```powershell
$result = python -m med_evidence search examples/manual.pdf "像素间距" -k 1 | ConvertFrom-Json
python -m med_evidence open examples/manual.pdf $result.hits[0].evidence_id
```

| 查询词 | 预期页码 | 核对内容 |
| --- | --- | --- |
| 测量输出字段 | 1 | 面积换算示例 |
| PixelSpacing | 2 | 缺少间距时的输出 |
| 图像尺寸不匹配 | 3 | 掩膜尺寸与源图像不一致 |

## 多文档索引

经常检索同一批资料时，先用 `sync` 建库。以下命令可以分别在不同进程中执行。

默认 `--reading-order visual` 按页面位置排序。如果双栏文章被逐行交错读取，而 PDF 内部按栏目存储，可以为这批文档指定 `sync 资料目录 --reading-order native --db local/journal.sqlite3`。该选项保留文件内部文字顺序，不自动识别版面。请对照原页抽查段落、表格和图注。偏移量对应所选模式提取的页内文本。再次同步时保持相同选项，切换模式会重建索引，需要重新运行 `embed` 才能使用向量检索。

```powershell
python -m med_evidence sync examples
python -m med_evidence list
python -m med_evidence query "像素间距" -k 1
$result = python -m med_evidence query "像素间距" -k 1 | ConvertFrom-Json
python -m med_evidence show $result.hits[0].evidence_id
```

`sync` 读取目录顶层的普通 PDF 文件，跳过符号链接。每个索引绑定一个目录。默认写入 `local/library.sqlite3`，要使用其他资料目录，可在这四条命令中分别加上相同的 `--db local/another.sqlite3`。索引含目录路径、文件名和提取的原文，请保存在本机受控目录中，避免上传。

| 场景 | 再次同步时的处理 |
| --- | --- |
| 文件未变化 | 读取文件计算 SHA-256，复用片段及全文索引，跳过 PDF 解析 |
| 改名或添加相同副本 | 同一内容只索引一次，命中的 `sources` 列出所有文件名 |
| 修改或删除文件 | 解析新增内容，清理失去全部来源的旧内容和引用。空目录同步会清空该库 |
| 更改切分设置 | 使用新的 `--chunk-size` 和 `--overlap` 重建，后续同步请沿用同一组参数 |
| PDF 解析失败 | 本次同步整体回滚，仍可查询上一次成功的快照 |

`list` 展示文件、哈希、无文本页和切分参数。`query` 在全部片段上统一排序，`show` 按证据 ID 回读。两者只读取上次同步的快照，原文件发生变化后请主动执行 `sync`。如需核对磁盘上的当前文件，可用 `open` 和相同的切分参数验证引用。

`sync` 的 `added`、`updated`、`unchanged`、`removed` 按文件名统计。`parsed` 和 `reused` 按去重后的内容统计，两者之和等于 `unique`。例如连续两次执行 `sync examples`，第二次应看到 `parsed=0`、`reused=1`。`sync_ms` 记录同步耗时，`query_ms` 记录打开索引、检索和读取命中片段的耗时，均不含命令行启动和打印时间。

## 离线检索评测

用独立索引复现[示例评测集](../examples/evaluation.json)的结果。先同步示例目录，再对同一个索引分别取前 1 个和前 3 个片段。

```powershell
python -m med_evidence sync examples --db local/eval.sqlite3
python -m med_evidence evaluate examples/evaluation.json --db local/eval.sqlite3 -k 1
python -m med_evidence evaluate examples/evaluation.json --db local/eval.sqlite3 -k 3 --details
```

评测与 `query` 共用全文检索和排名逻辑。每次评测只读同一个数据库快照。`-k` 的范围为 1 到 20。先取前 K 个片段，再按文档和物理页码核对相关页。同一页的多个片段占用各自的排名，计算覆盖率时该页只计一次。

| 输出 | 单题算法 | 统计范围 |
| --- | --- | --- |
| Hit@K · `hit_at_k` | 至少命中一个相关页记 1，否则记 0 | 有答案题 |
| Recall@K · `recall_at_k` | 命中的不同相关页数除以全部相关页数 | 有答案题 |
| MRR@K · `mrr_at_k` | 首个相关片段的排名倒数，未命中记 0 | 有答案题 |
| 空结果率 · `empty_rate` | 未返回片段记 1，否则记 0 | 无答案题 |

各项按题取平均，缺少对应题型时返回 `null`。`--details` 展示每题标注的相关页 `relevant`、实际片段的页码顺序 `ranked` 和单题得分。例如相关页为第 2、3 页，前三个片段依次来自第 1、1、3 页，则命中得 1，召回率为 1/2，倒数排名为 1/3。

评测集中的 `documents` 记录文件名与 SHA-256，可用 `list` 查看。索引中每份独立内容选一个名称，改名或更换文件后需复核标注。每个问题的 `relevant` 按文件名列出从 1 开始的物理页码，空对象 `{}` 表示资料中没有答案。文档版本不匹配或标注页没有片段时，评测会报错。

示例只含一份三页合成手册、12 道有答案题和 3 道无答案题。默认设置下每页只有一个片段，K 为 3 时可以覆盖整本手册。命中相关页不能保证片段内含完整答案，空结果率也不代表生成模型的拒答能力。

## 可选的本地向量检索

默认的 `query` 和 `evaluate` 使用 BM25。指定 `--model-dir` 时使用向量检索，追加 `--hybrid` 可融合两路结果。模型加载和推理在本地完成。仅使用可信模型，模型文件与数据库保存在 `local/` 下。

准备一对匹配的 `local/encoder/model.onnx` 与 `local/encoder/tokenizer.json`。当前支持单文件 ONNX 编码器，输入为 int64 的 `input_ids`、`attention_mask`，可选 `token_type_ids`。第一项输出的形状应为 [批量大小, 序列长度, 向量维度]。编码器需支持首个 token 池化，且查询和文档可直接使用原文编码。输入超过 512 个 token 时会报错，请缩短查询或减小切分长度。

```powershell
python -m pip install ".[pdf,vector]"
python -m med_evidence sync examples --db local/vectors.sqlite3 --chunk-size 60 --overlap 10
python -m med_evidence embed --db local/vectors.sqlite3 --model-dir local/encoder
python -m med_evidence query "蒙版与原片长宽不符该怎么办" --db local/vectors.sqlite3 --model-dir local/encoder -k 3
python -m med_evidence evaluate examples/evaluation.json --db local/vectors.sqlite3 -k 3
python -m med_evidence evaluate examples/evaluation.json --db local/vectors.sqlite3 -k 3 --model-dir local/encoder
```

- `embed` 将归一化的 float32 向量存入同一 SQLite 库。数据库保留每个片段的一份向量，指纹绑定模型、分词器和编码规则。更换模型时重新编码，失败会回滚。
- 每次 `sync` 后运行一次 `embed`，未变片段会复用已有向量。缺少向量或指纹不一致时，向量检索会提示补建，BM25 仍可独立使用。
- 当前逐个比较余弦相似度，适用于小型文档集。默认取分数最高的 K 个片段，可能为无答案问题返回无关内容。可在向量查询与评测时加入 `--min-score 0.5` 尝试过滤，支持范围为 [-1, 1]。阈值需另用验证集选择，分数不表示正确概率。
- 两种检索共用证据 ID 和 `show` 命令。`query_ms` 包含查询编码和检索，不含模型加载时间。

## 混合检索与排名融合

先按上一节运行 `sync` 和 `embed`。查询与评测均可使用相同的混合检索参数。

```powershell
$options = @("--db", "local/vectors.sqlite3", "--model-dir", "local/encoder", "--hybrid", "--min-score", "0.5", "--candidates", "10", "-k", "3")
python -m med_evidence query "哪些异常情况会导致不能换算面积" @options
python -m med_evidence query "哪些异常情况会导致不能换算面积" @options --one-per-page
python -m med_evidence evaluate examples/evaluation.json @options --details
python -m med_evidence evaluate examples/evaluation.json @options --one-per-page --details
```

1. 在同一索引快照中分别执行 BM25 和向量查询。每路最多取 `--candidates` 条，默认取 10 和 K 中较大的值，可指定 K 至 20 之间的整数。`--min-score` 只过滤向量候选，BM25 仍可单独召回片段。缺少向量时请先补建。
2. 按证据 ID 合并两路结果，计算倒数排名融合分数（RRF）。每个片段在每路首次出现的名次为 r，从 1 起算，贡献 `1 / (60 + r)`，未出现贡献 0。两路贡献相加得到 `score`。同分时优先 BM25 名次靠前的片段，再按证据 ID 排序。查询结果中的 `bm25_rank` 和 `vector_rank` 为原始名次，`null` 表示未进入该路候选。
3. 默认按融合分数从高到低返回前 K 条。加上 `--one-per-page` 时，先在完整候选中为每份文档的每页保留最终排名最高的片段，再取前 K 条。结果可能少于 K 条，也可能舍弃同页的互补信息。

RRF 分数仅用于排序。即使两路都命中，也应通过 `show` 核对引用是否回答了问题。

## 可选的交叉编码重排序

沿用混合检索的索引和依赖。在 `local/reranker/` 下另行放置可信的单文件 `model.onnx` 和配套的 `tokenizer.json`。重排序模型需接收问题与片段组成的文本对，使用与向量模型相同的输入字段类型，第一项输出应为形状 [1] 或 [1, 1] 的单个相关性分数，分数越大越相关。两段文本与特殊标记合计超过 512 个 token 时会报错，请缩短问题或减小片段长度。

```powershell
$options = @("--db", "local/vectors.sqlite3", "--model-dir", "local/encoder", "--hybrid", "--min-score", "0.5", "--candidates", "10", "-k", "3")
$question = "哪些异常情况会导致不能换算面积"
python -m med_evidence query $question @options
python -m med_evidence query $question @options --rerank-dir local/reranker
python -m med_evidence evaluate examples/evaluation.json @options --rerank-dir local/reranker --details
```

启用 `--rerank-dir` 后，每个融合候选的完整片段都会和问题一起送入模型，逐条重新打分。同分时保留原 RRF 顺序，随后才执行可选的同页去重和前 K 条截取。每路最多取 N 条时，最多需要对 2N 个问题与片段对执行推理。未被任何一路召回的片段不会参与重排序。

结果中的 `score` 是重排序模型的原始分数，可以为负值。`rrf_rank` 和 `rrf_score` 记录融合阶段的名次与分数。`--min-score` 仍只过滤向量候选。重排序不会自动拒绝无答案问题。移除 `--rerank-dir` 即可复用原有 RRF 排序，切换重排序模型无需重新生成文档向量。

## 使用本地模型做抽取式问答

先用 `--preview` 检查问题和证据。这个步骤无需生成模型。已有索引时可直接运行第二条命令。

```powershell
python -m med_evidence sync examples --db local/qa.sqlite3
python -m med_evidence ask "像素间距缺失时保留什么" --db local/qa.sqlite3 --preview
```

要生成回答，请准备可信的 GGUF 指令模型，需内置兼容的对话模板并支持中文。将文件放在 `local/generator/model.gguf`，也可用 `--llm` 指定路径。安装可选依赖时，若当前平台没有预编译包，需要本地 C++ 编译环境。

```powershell
python -m pip install ".[qa]"
$result = python -m med_evidence ask "像素间距缺失时保留什么" --db local/qa.sqlite3 | ConvertFrom-Json
$result.answer
foreach ($citation in $result.citations) {
    python -m med_evidence show $citation.evidence_id --db local/qa.sqlite3
}
```

在同一份索引上，`ask` 可复用 `query` 的检索参数。默认使用 BM25。已准备好前两节的向量索引和模型时，可以尝试：

```powershell
python -m med_evidence ask "哪些异常情况会导致不能换算面积" --db local/vectors.sqlite3 --model-dir local/encoder --hybrid --min-score 0.5 --rerank-dir local/reranker -k 3
```

- 从前 K 条结果取完整片段，按证据 ID 去重。超出剩余预算的片段整段跳过。`--context-chars` 默认 1600，只计算原文字符数。模型的 4096 个 token 窗口还需容纳问题、模板和输出，超长时可调低预算。
- 模型只生成选中片段的编号数组。程序校验编号后拼接原文作为回答，展示时合并连续空白。`citations` 保留原始文本、文件名、页码、证据 ID 和本轮编号。回答中的方括号编号对应本轮片段，页码请看 `page`。
- 每个入选片段需与问题至少共享一个检索词。全部引用合计至少覆盖两个不同的查询词，只有一个查询词时要求匹配该词。中文按相邻双字切词。这条保守规则可能误拒同义改写，也可能放过包含多个相同词的无关片段。
- `answered` 表示返回了带引用的原文摘录。`abstained` 表示拒答，`reason` 区分零命中、预算不足、模型未选中资料、格式错误、无效引用和词语匹配不足。模型加载失败或输出被截断会报错。
- 引用可回读只能证明片段的来源。切分时可能丢失上下文，模型也可能选择多余或不完整的片段。请对照原文核查适用条件。示例仅演示软件行为。

## 评估问答与拒答

使用前一节的本地指令模型和已同步的索引。以下命令采用默认 BM25。向量库建好后可以切换到混合检索和重排序。

```powershell
python -m med_evidence evaluate-qa examples/evaluation.json --db local/qa.sqlite3
python -m med_evidence evaluate-qa examples/qa_challenge.json --db local/qa.sqlite3 --details
```

在已完成向量编码的索引上比较三种策略，再用指定策略检查一条回答。

```powershell
$options = @("--db", "local/vectors.sqlite3", "--model-dir", "local/encoder", "--hybrid", "--min-score", "0.5", "--rerank-dir", "local/reranker")
python -m med_evidence evaluate-qa examples/evaluation.json @options --details
python -m med_evidence ask "蒙版与原片长宽不符该怎么办" @options --policy aliases
```

每题只检索一次。所有题的证据在同一索引快照内读取，释放读事务后，针对有上下文的每道题生成一次编号。三种策略共用这些编号。标注页和短语仅用于计分。

| `ask --policy` | 引用匹配规则 |
| --- | --- |
| `strict`（默认） | 保留原有的双词匹配规则，只有一个查询词时匹配该词 |
| `relaxed` | 至少匹配一个词，可能误答只含相同关键词的问题 |
| `aliases` | 将少量影像术语归一后应用原有规则，如“蒙版”和“掩膜”。仅影响引用筛选，不改检索排名 |

题集沿用检索评测的文档指纹、问题和标注页。有答案题可添加 `phrases` 字符串数组，每条关键短语必须完整出现在某一个引用片段中。匹配区分大小写，连续空白折叠为一个空格。无答案题填写空的 `relevant` 对象，省略短语。

| 指标 | 计算方法 |
| --- | --- |
| `full_coverage_rate` | 有答案题中，引用覆盖全部标注页的比例，允许多引 |
| `exact_pages_rate` | 有答案题中，去重后的文档与页码集合和标注完全一致的比例 |
| `all_phrases_rate` | 有短语标注的题中，所有要求的短语都出现在引用里的比例 |
| `refusal_rate` | 无答案题中，零命中、模型未选择证据或词语匹配不足而拒答的比例 |

以上指标没有对应样本时返回 `null`。有答案题的误拒计入分母。无答案却返回摘录计为 `false_answers`。无效模型输出、越界引用和预算不足单列为 `errors`，不计为正确拒答。模型运行异常会中止评测。`--details` 返回每题的证据 ID、缺失短语和拒答原因。

两套题都基于同一份三页合成手册。补充题包含“编辑像素间距”等与手册用词接近、但手册没有回答的问题。页码或短语命中均不能证明回答在语义上正确。

## 跟踪本地 Agent 的工具调用

使用问答章节准备好的本地指令模型和索引。先用一个问题观察候选编号、回读过程与实际引用。

```powershell
python -m med_evidence agent "像素间距缺失时保留什么" --db local/qa.sqlite3 -k 1
python -m med_evidence agent "费用报销流程" --db local/qa.sqlite3
```

如已按上一节配置混合检索的 `$options`，可以试试限制每次回读数量，以及限制整个任务的步数。

```powershell
python -m med_evidence agent "哪些异常情况会导致不能换算面积" @options --read-batch 2
python -m med_evidence agent "像素间距缺失时保留什么" @options --max-steps 1
```

`agent` 使用受限的只读工具。程序固定执行首次检索，随后让本地模型根据候选摘要和已读原文生成 JSON 工具请求。每轮按当前状态约束可选工具和编号，再由程序独立检查请求。模型无法指定数据库路径或执行任意命令。

| `trace` 中的步骤 | 允许的动作 |
| --- | --- |
| `search` | 默认按问题检索一次，给去重后的候选分配本轮编号。无候选时直接停止 |
| `read` | 按未读编号回读完整原文。超预算的片段整段跳过，编号不再使用 |
| `answer` | 只能引用已读编号，沿用问答的用词匹配校验。查看 `sources` 和 `accepted` 可比较模型选择和实际保留的编号 |
| `abstain` | 模型主动放弃回答 |
| `rejected` | 拦截格式错误、未知工具或当前不可用的调用 |

例如 `{"tool":"read","sources":[2]}` 表示回读本轮第 2 个候选。该编号在后续轮次保持不变。核对页码和内容时使用 `citations` 中的 `page` 与 `evidence_id`，可以通过 `show` 再次查证。

- `--max-steps` 默认 5，包含首次检索和最终回答。步数用尽会返回 `step_limit`。一次成功回答至少需要 3 步。`--read-batch` 默认每步最多回读 3 段。
- `--context-chars` 默认 1600，限制累计读入的原文字符数。模型还会看到问题、工具清单以及每个未读候选最多 80 字符的摘要。模型调用期间不持有数据库读事务。回读时找不到原证据或发现来源变化会报错，请重新检索。
- 与 `ask` 相同，默认使用 `strict`，可用 `--policy aliases` 切换术语归一。模型可能一次选中全部候选，也可能提前停止。工具调用通过校验仅说明操作和引用符合约束，仍需核对内容。
- `steps` 统计记录条数，包括拦截和停止动作。模型运行异常会中止命令。工具只读取索引。

## 推理时限、重试和回读范围

`agent` 和 `measure --explain` 均支持下面的参数。使用上文准备的本地索引和指令模型即可运行。

```powershell
python -m med_evidence agent "像素间距缺失时保留什么" --db local/qa.sqlite3 --model-timeout 60 --retries 1 --allow-page 2
python -m med_evidence measure examples/mask.png --shape 32 32 --explain --db local/qa.sqlite3 --model-timeout 60 --allow-page 1 --allow-page 3
```

第一个示例只允许模型看到第 2 页的候选。第二个示例排除了说明间距缺失的第 2 页，仍能得到前景像素数，但无法引用该规则。

- `--model-timeout` 单位为秒，须大于 0 且不超过 600。默认在当前进程推理，不设置时限。启用后每次生成单独计时，首次包含进程启动与加载权重。健康的子进程在本轮复用，超时后终止并回收。检索、重排、进程清理与等待重试的时间另计。
- `--retries` 默认为 0，整轮最多 2 次。仅推理超时或连接中断可重试，分别等待 100、200 毫秒。失败尝试占用步骤，剩余步骤不足以回读并提交时停止。已完成的检索、测量和回读不会重跑。模型加载失败、输出不完整、无效工具和越界编号均不重试。
- `--allow-page` 可重复指定，省略时不限制页码。对每份文档使用相同的物理页码集合。在本地检索和重排得到前 k 条后过滤，再给模型分配候选编号，过滤后不补齐。回读原文时再次核对页码。此选项只控制当前 Agent 可见的片段，不能替代用户身份校验、索引隔离或其他命令的访问控制。

查看 JSON 中的 `status`、`reason` 和 `trace`。例如 `abstained / page_denied` 表示候选全部被过滤，`failed / model_timeout` 表示推理超时且无法继续。推理失败时不写入对话历史，不编造引用，已完成的测量结果仍保留。每次推理异常在轨迹中占一条 `model` 记录，`retry` 表示是否继续尝试。

## 可选的任务分解和检索词改写

给 `agent` 加上 `--plan`，在同一索引快照中先查原问题，再按规则决定要不要补查。以下例子使用问答章节的索引和本地指令模型。第一条使用关键词检索，第二条复用前面的混合检索参数。

```powershell
python -m med_evidence agent "蒙版与原片长宽不符该怎么办" --db local/qa.sqlite3 --plan --policy aliases
python -m med_evidence agent "像素间距缺失时保留什么？掩膜尺寸不一致怎么办？" @options -k 2 --plan --policy aliases
```

1. **拆分双问题**。识别问号、分号、带疑问词的并列问句和部分“或……分别怎么办”句式。恰好能拆成两问时，按术语表归一后分别检索。引用中若缺少某一问的特有词匹配，返回 `partial_evidence`，在 `missing_parts` 中标出子问题序号。
2. **单问题补查**。没有候选，或候选摘要合计匹配不到两个不同查询词时，尝试替换已知术语，例如“蒙版”改为“掩膜”。只有一个查询词时匹配该词即可。改写后与原问题相同就不重复查。
3. **合并证据**。先取各补查结果的第一名，再取原查询第一名，之后依次轮流取下一名。按证据 ID 去重，开启 `--one-per-page` 时再按文档和页码去重。最终候选总数不超过 `-k`。模型看到的仍是原问题。`--policy aliases` 单独控制引用校验时的术语归一，默认严格匹配可能过滤掉同义词证据。
4. **控制开销**。每次检索占一步。单问题最多查两次，双问题最多查三次。补查前预留一次回读和一次提交的步数，预算不足时跳过整组补查。需要分批读多次时可增大 `--max-steps`。

启用后，`trace` 会包含原问题和实际检索文本，分享前注意脱敏。最后一条检索记录中的 `candidates` 列出合并结果，每个候选的 `via` 表示命中它的检索步骤序号。规则只检查文字重合，无法保证两问都得到完整解释。补查也可能挤掉原本相关的片段，适合结合实际题集做对照。

## 本地多轮对话

使用问答章节的本地模型和索引。给 `agent` 指定会话名后可以跨进程追问。下面的第一条命令记录当前轮次，便于重复演示时回到同一问题。

```powershell
$chat = @("--db", "local/qa.sqlite3", "--session", "demo")
$first = python -m med_evidence agent "像素间距缺失时保留什么？" @chat | ConvertFrom-Json
$first.answer
python -m med_evidence agent "这种情况下还能输出平方毫米面积吗？" @chat
python -m med_evidence agent "掩膜尺寸不一致时怎么办？" @chat --standalone
python -m med_evidence agent "还需要核对什么？" @chat --from-turn $first.turn
python -m med_evidence history demo --db local/qa.sqlite3 --limit 4 --answers
```

- 默认不保存历史。开启会话后，按索引文件和会话名分开保存最近 20 轮。会话名区分大小写，允许 1 到 64 个文字、数字、短横线或下划线。会话名仅用于本机区分对话，不提供身份认证或用户访问控制。
- 以“这种情况下”“这时”“那还”等开头时，程序尝试沿用紧邻上一轮成功回答的主题。其他问句默认独立处理。`--from-turn` 可指定保留范围内的某一轮，`--standalone` 可强制换题。遇到历史缺失、上一轮拒答、双问题指代不清或超出预算时，返回 `clarify`，不调用模型、不新增轮次。
- `from_turn` 记录本次参考的轮次，`effective_question` 展示实际提交给 Agent 的问题。条件句优先保留开头的条件，其他情况沿用原提问。连续追问只继承这个主题。历史主题默认不超过 160 个字符，可用 `--memory-chars` 调整，合并后最多 400 个字符。原文预算仍由 `--context-chars` 控制。
- 追问每次重新检索。引用还须同时匹配历史主题和新问题的用词。若主题含“缺失”“缺少”“未提供”等字样，片段也要提及缺失条件，避免把普通换算公式当作缺少参数时的依据。无可用片段时返回 `weak_follow_up`。这是文字规则，可能漏掉同义表达或跨段证据，也不能保证缺失的是同一字段。
- 会话数据在索引旁的 `<索引文件名>.sessions.sqlite3` 中明文存储，包含用户问题、主题、状态和引用编号。请使用合成或已脱敏的资料。回答正文通过 `history --answers` 从索引回读。文档清单、内容摘要或切分设置变化后，旧版本的记录不参与当前对话。同一会话并发写入时，过期的请求会收到冲突提示。

## 二维掩膜测量与规则核对

安装 `.[pdf]` 后可直接测量，无需模型或索引。示例是 32×32 的合成灰度 PNG，中央 10×10 个像素为白色。只接受 8 位、单帧、无透明度、像素值为 0 或 255 的掩膜，白色为前景。单文件上限 16 MiB，每边最多 16384 像素，像素总数不超过 16777216。

```powershell
python -m med_evidence measure examples/mask.png --shape 32 32
python -m med_evidence measure examples/mask.png --shape 32 32 --spacing 0.5 0.5
python -m med_evidence measure examples/mask.png --shape 64 64 --spacing 0.5 0.5
```

`--shape` 填源图像的高、宽，`--spacing` 填行、列间距，单位为毫米。程序不从 PNG 的打印分辨率推算物理间距。三个命令都返回 100 个前景像素，只有第二条可以换算面积，得到 100 × 0.5 × 0.5 = 25 mm²。尺寸不符时优先报告尺寸问题。缺少间距、间距无效或尺寸不符时 `area_mm2` 为 `null`。已知间距且尺寸匹配的空掩膜面积为 0。

完成本地问答模型配置后可用 `--explain` 查找依据。请使用单独的示例索引，避免替换现有资料。

```powershell
python -m med_evidence sync examples --db local/demo.sqlite3 --chunk-size 60 --overlap 10
python -m med_evidence measure examples/mask.png --shape 32 32 --explain --db local/demo.sqlite3
```

一次本地测量后，程序按测量状态生成规则问题，复用 Agent 的检索、回读和引用检查，最多再执行 5 步。模型接收问题和手册片段，不接收掩膜文件或路径。可选的模型、检索及索引参数只在 `--explain` 下生效。

- `measurement` 保存像素数、面积、输入摘要及原因。可用 SHA-256 核对原始掩膜文件。
- `answer` 只摘录与当前情况对应的规则。方括号中的编号对应 `citations[].id`，物理页码看 `page`。可用同一索引的 `show` 命令回读 `evidence_id`。
- `status` 描述手册依据是否充分。缺少索引、没有命中或没有匹配规则时，返回 `abstained` 和空引用，保留测量结果。当前按示例手册的完整规则句核对，改写措辞或跨片段的规则可能被拒绝。

本功能仅演示合成二维掩膜的计数与单位换算，不执行分割，也不验证图像配准或元数据来源，不用于临床判断。

## React 工作台

在仓库根目录使用 Python 3.11 和 Node.js 24。首次安装并构建页面，然后启动本机服务。

```powershell
python -m pip install ".[api]"
npm.cmd --prefix web ci
npm.cmd --prefix web run build
python -m med_evidence sync examples --db local/workbench.sqlite3 --chunk-size 60 --overlap 10
python -m med_evidence serve --db local/workbench.sqlite3
```

打开 `http://127.0.0.1:8000/`。工作台由 FastAPI 直接提供，页面、图标和请求均使用本机服务。以后只需重新启动服务。未构建页面时仍可使用 API。修改前端后需要重新构建。开发时也可运行 `npm.cmd --prefix web run dev`，开发服务器将接口请求转发到本机 8000 端口。

| 页面 | 可尝试的操作 |
| --- | --- |
| 影像测量 | 查看默认合成掩膜，拖动、缩放或切换网格。上传自己的合成灰度 PNG 后核对源尺寸，重新填写行列间距，再点击「开始测量」 |
| 智能问答 | 在单次问答与多轮 Agent 之间切换。输入会话名并点击「载入会话」恢复记录，点击回答下方的编号查看原文 |
| 知识检索 | 选择候选数量，输入关键词，查看原始片段、页码和页内偏移 |

首页示例由 `node web/make-sample.mjs` 生成，256 × 256 像素，前景 15,292 像素。示例间距为 0.5 × 0.5 mm，面积为 3,823 mm²。青色和网格只用于预览，服务端读取原始掩膜。前景占比按前景像素数除以掩膜总像素数计算。修改参数后需要重新测量。「查阅手册依据」会传入同一文件与参数并设置 `explain=true`。

检索和基础测量无需生成模型。问答和手册解释需按上文配置 `.[qa]` 与本地模型。浏览器会话存储仅保留最近使用的会话名，问题与引用记录由本机服务管理。加载历史时可回读原文，不恢复旧的工具调用轨迹。

运行 `npm.cmd --prefix web test` 检查输入、引用和错误处理。端到端测试需要本机 Chrome、已配置的指令模型和上述示例服务。运行 `npm.cmd --prefix web run test:browser`，会新建一个测试会话，请使用独立的练习索引。可用环境变量 `WORKBENCH_URL` 指定本机地址，或设置 `BROWSER_CHANNEL=msedge` 使用 Edge。

## 超声原图量距

在「超声原图」选择或拖入一张脱敏 PNG 或 JPG（最大 16 MiB、16,777,216 像素，单边不超过 16,384 像素）。手动量距只在浏览器中处理。切换工作台标签会保留图片，移除、更换或刷新页面后清空标记。

1. 默认开启「两点量距」。在同一画面内依次点起点和终点，查看像素距离。可放大后再选点，点击缩放百分比恢复初始视图。撤销可取消起点或移除最后一条测量线。
2. 只有确定图像横纵比例一致、测量区域比例统一且知道参考线实际长度时，才选择「标定比例」。点击参考线两端，填入已知的毫米数。所有距离将按同一比例换算。重新画参考线后需重新填写长度。
3. 刻度不明、图片拉伸或有局部放大窗时，不要跨区域换算毫米。点击「移除标定」可返回像素记录。工具不识别病灶，仅供操作演示。

## 影像助手

1. 在「超声原图」打开一张脱敏 PNG 或 JPG。可先点「框选区域」在原图拖出矩形，也可导入等尺寸二值掩膜。
2. 点击「一键分析」直接得到分割、测量和特征摘要。这个快捷操作不调用语言模型，也不检索文献。有掩膜时复用现有轮廓。
3. 需要指定任务时，点「自定义任务」，输入「测量大小并提取影像特征」或「只查指南里垂直位的定义」，点击「生成计划」。请勿输入个人信息。检查工具、选区和检索词，模型缺失时可直接点击「手动选择」。
4. 点击「执行计划」查看摘要。如果选择了文献检索，摘要只显示命中数量。点击「在知识检索中查看」可核对原文，切回「超声原图」仍可查看本次影像分析。

规划接口 `POST /ultrasound/plan` 只接收 `instruction`（1–200 字）。明确的单独查文献或禁止分割等请求优先用规则处理，其他请求使用本机语言模型生成受限 JSON。模型不能指定网址、文件路径或执行代码。浏览器只调度下列工具，执行前可检查计划，不调用云端问答。

| 步骤 | 行为 |
| --- | --- |
| 分割或复用 | 没有掩膜时，测量和特征提取需要先调用本机分割服务。已存在时复用当前轮廓和人工修正。要求「不要分割」且没有掩膜时，请先导入。强制重分割用下方「自动分割」 |
| 测量和特征 | 读取与当前掩膜和点选位置对应的浏览器后台计算结果。默认取最大连通区域。未标定仅显示像素。无有效前景或分割失败时跳过相关项目 |
| 文献检索 | 将可编辑的关键词提交给本机 `/search`，最多返回 3 条候选。有「甲状腺超声」知识库时优先限定在该库，其他情况查全部本地文献。只查文献不会触发分割 |

更换图片会重置任务。调整阈值、手工修正、切换测量区域或更改标定后，旧摘要会清除。摘要由工具返回值组成，未自动填写分级或生成诊断。片段相关性和测量选区均需人工复核。

## 结节候选分割

无需模型即可点击「导入掩膜」。选择与原图相同尺寸、方向和视野的单通道 8 位 PNG，像素仅含 0 和 255。程序能检查尺寸，不能仅凭尺寸确认两者属于同一帧。

**本机推理设置**

1. 在仓库根目录安装 `python -m pip install ".[api,vector]"`，从同一目录启动本机服务。轻量容器默认不含分割权重和运行库。
2. 仅使用可信且有权使用的单文件 ONNX 模型。将一个 `.onnx` 文件放入 `local/segmentation/`，并在同目录的 `model.sha256` 中填写由发布方独立提供的 64 位十六进制摘要。两者只在本机保留。工作台不会下载模型。
3. 输入须为按双线性插值缩放的灰度图，浮点张量形状为 `[1,1,224,224]`，像素除以 255。输出须为单张前景概率图，形状为 `[1,224,224]` 或 `[1,1,224,224]`。请核对任务和归一化要求，文件校验通过不代表模型适用于特定图像。
4. 打开原图后页面调用 `GET /segment` 检查本机模型。放好文件后点击「重新检查」。点击「自动分割」才会通过 `POST /segment` 发送 224 × 224 灰度像素和原图宽高，浏览器不发送原始文件和文件名。画面里的文字仍可能可见，请先脱敏。

**框选与修正**

1. 点击「框选区域」，按住并拖动鼠标，选中目标及少量周围区域。尽量避开刻度、文字和局部放大窗。松开后检查黄色虚线框。可以反向拖动，选区宽高至少各 8 个原图像素。「恢复全图」取消选区。
2. 默认「等比例填充」会把选区按比例缩放，剩余部分居中补黑边。「直接拉伸」沿两个方向分别缩放，适合与旧结果对照。点击「自动分割」后只提交所选范围的缩略图和原图尺寸。重新框选或切换缩放方式需重新分割。
3. 拖动「分割阈值」实时调整青色区域，初始值为 0.50。阈值越高，保留的模型前景通常越少。该数值不代表患病概率。网页请求 `POST /segment?probabilities=true`，缓存本轮的 224 × 224 小端浮点概率图，跳过填充，再按最近邻映射到原图选区。未指定此参数的调用仍返回二值 PNG。
4. 点击「补画」或「擦除」，调整画笔半径，在图中按下或拖动，松开生效。画笔半径使用原图像素。手工修正在阈值处理后应用，只影响选区内像素。「撤销修正」回退一笔，调节阈值时保留修正。再次点击当前工具退出画笔模式。导入已有掩膜时按全图编辑，没有概率图，无法调节阈值。
5. 点击「查看原图」核对轮廓。「下载掩膜」保存与原图等尺寸的单通道 8 位二值 PNG。框外为背景，量距标记和选框不会写入文件。下载后可以在「影像测量」中打开。像素总数包含全部前景区域，无法直接作为单个结节的直径。无可靠像素间距时只保留像素结果。更换图片或刷新前请先下载需要保留的掩膜。

## 候选区域自动测量

在「超声原图」完成分割或导入掩膜后，浏览器在后台线程中对原图分辨率的二值掩膜计算几何特征。调节阈值、补画、擦除或撤销后会重新计算，不需要下载再上传。测量不额外发送影像，也不需要语言模型。

1. 先核对选区和轮廓。上下左右相邻的前景像素算同一区域，仅对角相接则分开。默认测最大区域，大小相同时取从上到下、从左到右先找到的一块。多块前景时，白色虚线框标出所测区域，点击「点选区域」后可在图上选择其他前景。点选后如果所选像素变成背景，工具暂停测量，需重新选择或点「改测最大区域」。
2. 黄色实线表示长径，粉色虚线表示短径。根据区域内像素中心的二阶中心矩求出两条正交主轴，沿轴从重心向两侧延伸到首次离开区域的位置，按两段完整弦长排序。对各向同性的形状沿图像水平和垂直方向测量。该定义可能与轮廓最远两点的距离不同。少于三个像素或无法穿过重心时不显示径线和长短径比。
3. 面积按所选区域的前景像素数统计。周长按暴露在背景或图像外的像素边累计，包含孔洞边界，斜边和锯齿会使结果偏大。圆形度按 4π × 面积 ÷ 周长² 计算，对轮廓栅格化敏感。长短径比为较长弦长除以较短弦长，与图像水平和垂直方向无固定对应关系。
4. 如已确认参考线的实际长度、图像比例一致且横纵像素间距相同，可在「手动量距」选择「标定比例」，依次点击参考线两端，填入毫米数。长度和周长乘以毫米/像素，面积乘以该比例的平方。移除标定后仅保留像素读数。比例未知时请留空。
5. 「导出数据」保存当前选区、阈值、修正笔数、测量结果、端点及标定信息，不含原图和掩膜。坐标原点为原图左上角，横向向右、纵向向下，单位为像素。若需复查，请另行下载当前掩膜。掩膜包含全部前景，自动测量面板只测选中的一块。轮廓触及选区边缘时可能被截断，需扩大选区核对。以上结果只描述二维候选区域，不能据此判断病变性质。

## 候选区域影像特征

在「超声原图」导入等尺寸掩膜或完成分割后，「影像特征」与「自动测量」使用同一块选中前景。浏览器从原图读取像素，叠加颜色、工具标记和缩放不参与计算。改动阈值、修正轮廓或切换区域会重新计算特征。特征处理无需额外模型或网络请求。

| 指标 | 计算方法 |
| --- | --- |
| 图像高宽比 | 与图像坐标轴对齐的前景外接框高度除以宽度，受画面方向影响。长短径比则根据穿过重心的两条主轴弦长计算 |
| 凸包填充率 | 所选区域像素数除以像素格角点形成的凸包面积，凹陷和孔洞都会影响该值 |
| 灰度 | 按 0.299 R + 0.587 G + 0.114 B 转为 0–255，透明处按黑色背景合成。输出均值、总体标准差、中位数与 32 组直方图，每组 8 个灰度级 |
| 边界灰度差 | 在水平或垂直方向跨越边界取样，内外各需连续 3 个像素，计算最内和最外像素间灰度差的绝对值，再取均值。跳过越出选框或跨入其他前景的样本，缺少有效样本时留空 |
| 亮点候选 | 仅在宽高均不小于 5 像素、面积至少 100 像素的区域筛查。灰度下限为 180 与向上取整的“均值加 2.5 倍标准差”两者中的较大值。按八邻域合并，保留 3–100 像素且不接触区域边界的亮区 |

点击「标记亮点」查看橙圈。白圈对应当前候选的中心，旁边显示以该点为中心的 64 × 64 原图局部。点击「下一处」切换。统计全部符合条件的亮区，按灰度峰值从高到低最多展示和导出 20 处。区域太小时显示空值，完成筛查但没有匹配项时显示 0。

点击「自动测量」中的「导出数据」，在 JSON 中查看 `image_features` 和 `feature_method`。候选坐标使用原图像素，导出不含图片。灰度和亮点受图像增益、标记、分辨率和选区影响。筛选参数仅用于软件演示，不据此自动判定回声类别、边界性质、钙化或风险等级。

## 超声报告工具

导航栏的「报告工具」独立处理已脱敏的中文甲状腺超声报告。支持粘贴、UTF-8 TXT 和未加密的文字版 PDF。单份上传上限 6 MiB、12 页 PDF、24,000 字符、60 条描述。仅导入可信文件，扫描件需先自行识别文字。

1. 点击「载入示例」，或导入本次报告，在编辑框核对文字和换行。每个结节单独一行，位置、尺寸和特征应在同一行。句号或分号也会分隔记录。若 PDF 列错位或换行截断了描述，请先手动修正。
2. 「提取结节」按规则识别常见位置、尺寸、成分、回声、边界、形态和部分分级写法。仅抄录能匹配到的原文，不自行推断分级。「核对缺项」列出前六项中未提取到的字段，不能据此断定报告漏写。
3. 加入上次报告后，可选「复查对比」。只列出侧别相同、尺寸可解析的候选，按原文核对同一人、同一结节和测量方向后配对。即使同侧也可能有多个结节。样例中的本次第 1 条应选上次第 2 条，本次第 2 条选上次第 1 条。确认后显示最大径差值 +2 mm 和 0 mm。差值只做算术计算，没有风险或疗效含义。
4. 可导出含原文的 CSV 或 JSON。修改报告后重新运行，修改配对后重新确认。刷新页面会清空输入和结果。请妥善保管下载的文件。

手动运行无需权重。配置本地模型时，可输入“对比两次结节尺寸”“帮我核对报告缺了哪些字段”或“提取结节位置”。本地模型只接收任务文字，选择白名单中的一项，工具由服务端运行。模型可能选错，可直接点击对应按钮。配对始终交由用户决定。此入口不调用云端，不将输入写入会话或知识库。

接口 `POST /reports/import` 接收名为 `file` 的表单文件。`POST /reports/run` 接收 JSON，`tool` 可取 `extract_nodules`、`check_report`、`compare_reports` 或 `auto`。选择 `auto` 时提供 `instruction`，不可传入配对。对比时先省略 `pairs` 获取记录编号，再提交同样的报告和人工确认的编号对。每对按本次、上次排列，编号从 1 开始。

```json
{
  "current": "右叶上极实性低回声结节，约1.2×0.8cm。",
  "previous": "右叶上极实性低回声结节，约10×7mm。",
  "tool": "compare_reports",
  "pairs": [[1, 1]]
}
```

## 本机文献管理

使用有写入权限的独立资料目录。先按上文安装 API 依赖并构建 React 工作台，然后在仓库根目录启动。

```powershell
New-Item -ItemType Directory -Force local/papers
python -m med_evidence sync local/papers --db local/papers.sqlite3 --reading-order native --chunk-size 400 --overlap 60
python -m med_evidence serve --db local/papers.sqlite3 --manage-dir local/papers --port 8024
```

打开 [文献管理](http://127.0.0.1:8024/#documents)。不传 `--manage-dir` 时不会注册管理接口。目录必须与索引绑定的目录完全一致。默认 Docker 演示不启用管理。仅在本机单用户环境使用，勿转发端口或导入不可信文件。

- **入库与归档**　上传顶层文字版 PDF，单份不超过 24 MiB 和 500 页，重复内容会被拒绝。替换沿用原文件名和元数据。删除和替换会把旧文件移至资料目录的 `.versions/<随机编号>/`，从当前索引移除旧版本。请保留独立备份，归档文件需要手动管理。恢复时从归档目录重新上传。资料盘需要支持硬链接。
- **资料信息**　上传或编辑时输入知识库、标题、类型、机构、年份、语言、DOI 和备注。知识库是同一索引内的分组，不能作为访问控制。可通过 `--catalog-seed` 传入 JSON 数组，按 `sha256` 匹配并初始化尚未登记的文献。示例字段有 `title`、`collection`、`kind`。元数据保存在当前索引中，重建索引前请另存重要信息。
- **检索范围**　“知识检索”和“智能问答”各自选择知识库或单篇文献。词法与向量两路均在取前 k 条之前筛选。切换模型或范围后，工作台按新范围载入历史。片段按 PDF 物理页码和提取文本偏移排列。
- **索引更新**　默认维护全文索引。需要向量时先按向量检索章节执行 `embed`，再给 `serve` 添加 `--model-dir local/encoder --hybrid`。若希望保留 BM25 检索并同步更新向量，可改用 `--update-encoder local/encoder`。上传和替换仅为缺少当前模型向量的片段编码。模型失败会回滚本次变更。
- **操作边界**　通过页面上传后立即生效。手动修改目录后须停止服务并重新同步。避免边写入边运行外部同步。仅接收同源浏览器操作，管理写请求需包含 `X-Med-Evidence: local` 请求头。

### 文献管理模式下的可选云端问答

工作台默认用本地模型。启用 `--manage-dir` 后，可在智能问答选择 DeepSeek。只在本机回环地址使用此功能，请勿暴露工作台端口。选取有权提交的非敏感资料，先核对预览中的实际问题和候选片段，再在密码框中输入个人密钥并确认。每轮都需要确认，调用可能产生费用。刷新页面或切回本地模型会清除页面内存中的密钥。

1. `POST /qa/preview` 仅在本机检索。追问可能补入上一轮的主题。没有候选或缺少必要的操作依据时，无需云端请求。
2. `POST /qa/stream` 重新检索并核对预览摘要。云端请求向 DeepSeek 官方接口发送固定提示、问题与编号片段，密钥仅用于鉴权。原 PDF、文件路径和整段历史不随请求上传。请检查片段本身是否含有个人信息。
3. 本地模型通过 SSE 返回进度和最终结果。云端模式在本机补查同页相邻重叠片段，按句末标点和带圈编号分条，对通过词项检查的原句分配编号。云端只选编号，服务核对后从本机取出对应文字，追问还需核对前文。只把正常完成的多轮结果写入本机会话，断流时舍弃临时摘录。停止接收无法撤回已经发出的内容和费用。
4. `GET /qa/history` 根据范围、模型和会话名回读历史。引用按证据编号与文本位置还原。核对原句只能检查文字来源，无法证明结论成立。表格、跨段条件、缩写和跨语言提问都可能造成遗漏或误判。

### 核对主引用与补充来源

工作台的本地单次问答和下方的离线对照评测默认整理引用。命令行 `ask` 可加 `--focus`，接口 `POST /ask` 可传 `"focus": true`。两者默认保留全部通过检查的片段。多轮工具调用和云端选句保持原有行为。

系统只处理模型已选中且通过校验的原文，按文档摘要与物理页码合并计算命中的问题词。英文会过滤常见虚词，中文按相邻双字匹配。同页片段一起保留或折叠。最强页至少命中三个不同词项时，才考虑折叠比它少命中至少两个词项的页。如果该页的每个匹配词都已被更强的保留页覆盖，就把它列为补充来源。同分页面互不折叠。整理后再次检查证据，不通过则恢复全部引用。

主回答沿用原始证据编号，编号可能不连续。展开“补充来源”可回读其他片段，接口通过 `supplementary` 返回它们的链接信息。词项重叠不能保证语义重复，核对条件、数值或例外时请同时阅读补充来源。

### 在工作台逐题比较检索和回答

准备好本地编码器、重排模型和 GGUF 后，用独立的示例索引运行以下命令。模型目录分别是 `local/encoder`、`local/reranker`、`local/generator/model.gguf`。先安装上文的 PDF、向量、问答和 API 依赖并构建网页。报告文件名须未被占用。

```powershell
python -m med_evidence sync examples --db local/study.sqlite3
python -m med_evidence embed --db local/study.sqlite3 --model-dir local/encoder
python -m med_evidence.experiment examples/evaluation.json --db local/study.sqlite3 --out local/study.json
python -m med_evidence serve --db local/study.sqlite3 --manage-dir examples --evaluation-report local/study.json
```

进入工作台的“评测”页。离线运行四种检索，每路融合候选取 10 条，最后保留 3 个片段，原文预算为 1600 字符。用同一个本地指令模型分别读取 BM25 与 RRF 的候选。页召回按题平均，短语按空白归一化后逐字匹配。没有标注短语的题不参与短语齐全率。模型生成错误单列并保留在对应分母中。中位耗时受模型冷启动、运行顺序和机器负载影响。

本地单轮问答用实际进入上下文的证据编号限制模型输出。例如，检索到三个片段但只有两个能放入预算时，只允许选择 1 和 2，最多两项，也可返回空列表。程序仍核对编号、合并重复引用并检查证据。输出达到长度上限时丢弃整条结果，评测单独记录 `output_limit`。

如有旧报告，可在上面的评测命令中加 `--baseline local/study.json`，将 `--out` 和服务的 `--evaluation-report` 都改为新文件名。对照要求文献摘要、切分设置、候选数上限、题序、分组、标注和各路候选页排名一致。相同页码可能包含不同片段，复现实验时还需自行固定模型、检索代码和上下文预算。筛选“基线异常题”可核对每道题前后的结果和输出 token 数。筛选“新增误答题”可检查先前未误答、本次却给出答案的库外题。

问答评测只对主引用计分。页齐全要求包含所有标注页，页完全匹配还要求不包含其他页。两者的分母都是所有有依据题。可筛选“多页标注题”“含补充来源”和“标注页被折叠”，逐项检查跨页证据。检索排名沿用整理前的候选。

逐题展开可回读引用。DeepSeek 路径单独使用 BM25 和本机候选原句，预览后按题确认，可能产生费用。模型只接收问题与候选，不接收标注。导出文件包含题集摘要、题号和该页的对照结果，不含密钥和原句。刷新前请导出。命中页和短语都不代表答案正确。

用量来自推理服务的实际回传。DeepSeek Flash 的人民币估算区间涵盖两档费率，缓存命中未知时按可能的上下限估算。费率变动后请按[官方价格表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing)核对。未返回用量或中断的请求不显示费用，实际以服务账单为准。报告包含问题、标注与文件名，仅在本机使用。更换资料或切分参数后请重新评测。

### 多页问题的逐页原文核对

在题集里为每题添加可选的 `anchors`，键为文件名加 `#` 和物理页码，值为该页一段可验证的原文。每张标注页恰好对应一段。示例使用仓库内的合成手册，替换 `examples/evaluation.json` 副本中的单个题目即可试验，文档摘要保持不变。

```json
{
  "query": "前景像素数如何参与计算，何时只保留计数",
  "group": "double",
  "relevant": {"manual.pdf": [1, 2]},
  "phrases": ["前景像素数乘以行间距和列间距", "保留前景像素数"],
  "anchors": {
    "manual.pdf#1": "前景像素数乘以行间距和列间距",
    "manual.pdf#2": "保留前景像素数"
  }
}
```

题组支持双页 `double`、三页 `triple`、跨文献 `cross` 和否定与例外 `exception`。组名只用于筛选。评测会在推理前检查标注，要求原文在指定文档、指定页的一个片段中连续出现，仅归一化空白。检索和生成都不使用标注。读到相同页码的另一份文档、同页的别处或跨片段拼出的文字均不能算命中。

运行上面的离线评测命令。也可以在启动工作台时重复传入 `--evaluation-report`，按参数顺序切换同一索引的多份有效报告。逐页核对表随筛选更新，仅统计含逐页标注的题。上行要求每张标注页都命中原文，下行累加实际命中的标注条数。

每条检索路径只生成一次，比较进入上下文的候选、通过校验的首条引用、折叠前的全部有效引用与最终主引用。拒答与异常仍在分母中。多页题只保留首条时必然无法覆盖全部页，可以比较命中条数。筛选“候选齐全但回答缺依据”查看预检拒答或选择不全的题。筛选“标注页被折叠”时，还应核对补充片段是否包含对应原文。逐字命中不代表回答已正确理解否定或例外条件。

### 本地单次问答的分路检索

工作台对明确的中英文并列问题启用分路检索和下文的逐项选证。命令行可在 `ask` 后加 `--decompose` 仅进行分路检索，接口 `POST /ask` 对应字段为 `"decompose": true`。可同时启用 `--focus` 或 `"focus": true` 整理引用。多轮工具调用与云端选句沿用原流程。

规则最多拆出三个检索短句。分句过短、重复或数量超过返回上限时沿用原查询。子问题与原问题共用文献范围和索引快照，按名次交错合并，按片段标识去重。优先保留各子问题的首条候选，剩余位置优先给不同文档或页面，同页的不同片段可以补位。每页一条的检索约束仍生效。达到上限即停止，原问题的结果不保证入选。最终按原问题和原文预算生成一次，界面可展开查看子问题。

当原先的连续缺词检查触发时，额外检查每个子问题是否都能在各自的单个片段中找到至少三个且不少于 40% 的不同问题词项，其中至少一个词项须为该子问题独有。同一片段还须在子问题词序列的前、后三分之一各命中至少一项。通过时允许继续处理。必需字段、操作意图、编号与引用原文仍按原检查执行。词项覆盖是启发式判断，可能错分并列项或遗漏重要限定，不能保证语义完整。

要比较检索策略，在已具备本地模型、示例索引和前文基线报告的环境中运行以下命令。输出文件需未被占用。

```powershell
python -m med_evidence.experiment examples/evaluation.json --db local/study.sqlite3 --decompose --retrieval-baseline local/study.json --out local/routed.json
```

指定 `--retrieval-baseline` 允许候选排名变化，要求题集文件摘要、文档、切分配置、题序、标注、检索方案与候选上限一致。`--baseline` 仍要求排名一致。将 `local/routed.json` 传给服务的 `--evaluation-report` 即可查看对照。原回答来自历史报告。“仅拆解”与新版共用本轮检索和生成，前者重放原检查，后者加入分句覆盖检查。旧预检拒答的题按拒答计分，重放不代表独立计时。逐页评测统计对应页原文齐全，常规评测统计页齐全，库外题另看误答与拒答。

### 子问题选证与补查

本地单次问答默认对已拆解的问题逐项核对。命令行使用 `ask --verify-parts`，接口 `POST /ask` 传 `"verify_parts": true`。这个选项自动启用分路检索。没有拆分时仍走普通问答。模型选出的原始编号、操作意图和必需字段继续接受校验。

1. 在原索引快照内，按子问题独立给片段排序。候选须通过该分句的证据检查，命中至少两个且不少于 40% 的不同词项，包含至少一个其他分句未用的词项。命中数量相同时沿用候选顺序。
2. 仅为没有合适候选的分句补查一次。默认取前六条，受检索器容量限制，沿用原文献范围、去重规则和每页一条设置。补查可能发生在整题预检拒答之前。初始检索指标和首次模型输入均不含补查片段。
3. 每项首选片段已在整题选中集合里时直接复用。否则只把该分句和一个候选交给本地模型再次选证，最多每项一次。整题明确拒答、输出非法或截断时停止，不从半截输出中提取引用。
4. 合并各项通过核对的引用，按片段编号去重，保留编号供回读，不再做页级折叠。任一项缺少依据时整题拒答。合并后的原文仍须符合字符预算和整题检查。词项匹配可能命中同页无关文字，展示的对应关系需要人工核对。

已有分路检索报告时，可运行以下对照。报告里 `part_checks` 逐项记录是否补查、是否重新选证及选中编号。`model_calls` 计入额外推理。网页上的“已补查”筛选追加检索，“重新选证”筛选额外调用模型。两种操作可能独立发生。

```powershell
python -m med_evidence.experiment examples/evaluation.json --db local/study.sqlite3 --verify-parts --retrieval-baseline local/routed.json --out local/verified.json
```

### 用新题做独立验证

评测前固定代码、模型、文档和切分设置。另建一份题集，每题设为 `"group": "holdout"`。有完整依据的题用 `relevant` 标页，给每个标注页设置 `anchors` 原文。没有完整依据的题使用空的 `relevant` 和 `phrases`，其中只有部分子问题能回答的题单独记录题号。题号从 1 开始，分组由出题时的标注决定，模型是否成功拆题不影响分组。

例如，第 5、6 题只有部分依据，历史题集位于 `local/previous.json`。先查重，运行本地评测，最后生成用于展示的报告副本。多份历史题集可重复传入 `--previous`。

```powershell
python -m med_evidence.holdout local/holdout.json --previous local/previous.json --mixed 5 6
python -m med_evidence.experiment local/holdout.json --db local/study.sqlite3 --verify-parts --out local/raw.json
python -m med_evidence.holdout local/holdout.json --previous local/previous.json --mixed 5 6 --report local/raw.json --out local/labeled.json
```

查重会忽略大小写、全半角、空白和标点，检查题目是否重复、标注短语是否与历史短语相同。语义相近的问题仍需人工核对。保存题集摘要和部分有依据题的编号，两次执行保持一致。题集摘要只涵盖文件内容，不含命令行参数。

展示前会核对题集 SHA-256、文献、题序和标注，保留原始报告。将 `local/labeled.json` 传给服务的 `--evaluation-report`，工作台会按单页、多页、全无依据、部分有依据分组。前两组看最终主引用是否包含每个指定页的原文，后两组看是否正确拒答。分开看检索命中、最终引用和拒答表现，不能把页命中当作答案正确。用已看过的失败题改规则后，应另准备新题复核。

### 证据不足时怎样处理

单次问答与工作台会先检查当前候选，再检查模型最终引用的原文。普通 Agent 在核准回读编号后检查引用，多轮追问还会在筛选上文条件后复核。检查只读取问题和对应片段，评测标注不参与判断。

| 原因 | 含义 | 如何复查 |
|---|---|---|
| `missing_focus` | 主题用词有重合，但连续多个词在证据里找不到 | 缩短问题或用文献原词再次检索，核对原文是否包含所问对象 |
| `missing_value` | 询问邮箱、电话、链接、截止日期或文件大小，但候选中没有相应格式的值 | 检查文档是否只列出了空白字段 |
| `missing_attribute` | 问题明确询问某个编号、名称等属性，片段中未找到相邻的字段和值 | 核对值是否属于另一个字段，或只是待填标记 |
| `missing_relation` | 问题询问谁执行了某个动作，片段里未找到与对象相连的操作和署名 | 核对动作、对象和署名是否出现在同一处 |
| `weak_overlap` | 可用原文与问题缺少足够的共同词项 | 检查检索范围、语言与切分位置 |

例如，问 “What is the project code for registration?” 时，单独的 “Project code: ___” 配上另一段的编号仍然缺少依据。问 “Who approved the protocol?” 时，“Lee approved the schedule” 无法说明谁批准了协议。可在评测页按“缺少字段值或人物依据”筛选，复查两类问题。逐项选证允许使用补查找到的合格候选通过预检，但最终只检查选中的原文。

这些启发式规则仅识别部分中英文问法，可能误拒同义改写或跨片段证据，也可能放过同名对象的其他数值或署名。通过检查仍需人工核对。生成异常、无效编号和超时均不计为正确拒答。

评测题可选填 `group`，使用 `regression`、`development`、`holdout` 分别标记回归、调试、独立验证题。用上节命令生成报告后，逐题核对区域可按题组与结果筛选。正确拒答按库外题计，误拒按有依据题计。未调用模型统计预检直接结束的题数，与拒答结果有重叠。页面上方汇总表始终展示完整题集。

## 本地 FastAPI 服务

在仓库根目录用单独的示例索引启动服务。默认仅监听本机回环地址，按 Ctrl+C 停止。

```powershell
python -m pip install ".[api]"
python -m med_evidence sync examples --db local/demo-api.sqlite3 --chunk-size 60 --overlap 10
python -m med_evidence serve --db local/demo-api.sqlite3 --port 8000
```

用浏览器打开 `http://127.0.0.1:8000/docs`。交互文档的前端资源默认从外部加载。也可直接请求接口，模型推理和索引检索都在本机完成。在另一个 PowerShell 窗口运行下面的例子。

```powershell
$base = "http://127.0.0.1:8000"
$body = @{ question = "像素间距缺失时保留什么？"; k = 1 } | ConvertTo-Json
$result = Invoke-RestMethod -Method Post -Uri "$base/search" -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
Invoke-RestMethod -Uri "$base/evidence/$($result.hits[0].evidence_id)"
```

| 请求 | 输入和用途 |
| --- | --- |
| GET `/health` | 检查进程是否响应及索引、权重文件是否存在，不加载模型 |
| POST `/search` | JSON 字段 `question` 和可选的 `k`，返回候选片段 |
| GET `/evidence/{evidence_id}` | 回读原文、物理页码和字符偏移 |
| POST `/ask` | 一次抽取式问答，返回引用或拒答原因 |
| POST `/agent` | 支持 `plan`、`allow_pages`、`max_steps` 和可选的 `session`。使用同一会话名追问，可用 `from_turn` 指定轮次 |
| GET `/sessions/{session}/history?answers=true` | 回读当前索引版本的历史答案 |
| POST `/measure` | 表单上传 `mask` 文件，填写 `height`、`width`，可成对提供 `row_mm`、`col_mm`，设 `explain=true` 查询依据 |

检索、回读和单独测量不需要指令模型。问答、Agent 和测量解释使用上文的 `.[qa]` 环境及本地权重。路径只由启动参数指定。可沿用检索命令的 `--model-dir`、`--hybrid` 和 `--rerank-dir`，请先为对应索引生成向量。服务默认单次推理限时 60 秒，Agent 整轮最多重试 1 次，可用 `--model-timeout` 和 `--retries` 调整。

服务复用一个推理进程。模型忙时返回 429，响应头 `Retry-After` 标明建议等待秒数。其他常见状态有 404 引用不存在、409 会话冲突、413 掩膜过大、422 参数错误、503 模型或索引不可用、504 推理超时。证据不足时返回 200 和 `status=abstained`。测量解释失败时先检查响应中的 `measurement`。

本地单用户实验未配置登录或多用户隔离。会话名用于查找记录，不能证明身份。请仅用合成资料，避免对外开放服务。安装 `.[api,test]` 可运行含 HTTP 接口测试的完整测试集。

## 检索与回读

1. 逐页提取 PDF 文本。默认每段最多 400 个字符，相邻片段不重叠，优先选取后半段的句末或换行。物理页码从 1 开始。
2. 查询和文档使用相同的 Unicode 规范化规则。保留英文数字词，将连续汉字拆为相邻双字词。例如“像素间距”产生“像素”“素间”“间距”。
3. 单文件命令在内存中建索引，多文档命令使用磁盘索引。两者均通过 SQLite FTS5 的 BM25 排序。返回分数取负后越大越靠前，只用于比较同一次查询中的片段。
4. 证据 ID 绑定文件哈希前缀、页码、原文区间和片段摘要。文件内容更新后需重新检索。字符位置以提取出的页内文本为准，从 0 起算，左闭右开。

## 调整片段长度和重叠

单文件命令 `search` 和 `open` 都会从文件重建索引。两次命令请使用相同的切分参数，否则旧证据 ID 可能无法定位。示例手册每页不足 400 个字符，可以缩小窗口观察同一页的多个片段。

```powershell
$result = python -m med_evidence search examples/manual.pdf "像素间距" --chunk-size 60 --overlap 10 -k 1 | ConvertFrom-Json
python -m med_evidence open examples/manual.pdf $result.hits[0].evidence_id --chunk-size 60 --overlap 10
```

`--chunk-size` 是每个片段的字符上限，重叠部分计入其中。`--overlap` 是页内相邻片段最多共享的字符数，必须满足 `0 <= overlap < chunk_size`。遇到短句或小数边界时，实际重叠可能更少。片段不会跨页。

例如将“请核对像素间距是否有效。”按 6 字符切分时，“间”和“距”会被分开。重叠 1 字符后，下一段以“间距”开头，双字词检索即可命中。过高的重叠会增加索引大小和重复命中。

## 测试与限制

```powershell
python -m pip install ".[api,test]"
python -m unittest discover -s tests -v
npm.cmd --prefix web ci
npm.cmd --prefix web test
npm.cmd --prefix web run build
```

仅处理本地可信、未加密的文本型 PDF，单文件上限 24 MiB 或 500 页。空文本页在 pages_without_text 中列出，暂不支持 OCR。单字中文查询、同义改写和复杂版面可能影响命中结果。

示例手册为自编软件测试材料。复现示例文件可安装可选依赖 `.[fixtures]`，然后运行 `python examples/make_manual.py`。
