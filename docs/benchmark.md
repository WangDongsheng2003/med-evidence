# 本地检索与会诊评测

核对任务完成、失败恢复、冲突和缓存复用时，可直接运行[工作流回归](workflow-results.md)。该入口自带合成记录，无需导入文献。

工作台的文献范围设置同样适用于会诊。选择知识库或某一篇文献后，新病例的计划会显示检索范围。补查、补充会诊和恢复历史沿用首次范围。范围失效时需要重新选择并开始新病例。报告原文中的多径尺寸可以按原句回读，标有“对象待核”的数字不参与自动比较。

## 比较两种 PDF 索引

在仓库根目录运行。以下命令使用同一批文字版 PDF 和同一份标注。请将 PDF 放在单独目录，避免增量同步移除现有库的其他条目。评测使用临时只读副本，报告不写入问题、答案、病例、文献路径和原文。请使用独立的输出文件，重复运行会覆盖同名报告。

```powershell
python -m med_evidence sync local/papers --db local/evaluation/native.sqlite3 --reading-order native --chunk-size 400 --overlap 60
python -m med_evidence sync local/papers --db local/evaluation/sections.sqlite3 --reading-order structured --chunk-size 400 --overlap 60
python -m med_evidence.retrieval_benchmark --db local/evaluation/native.sqlite3 --datasets local/labels.json --out local/evaluation/native.json
python -m med_evidence.retrieval_benchmark --db local/evaluation/sections.sqlite3 --datasets local/labels.json --out local/evaluation/sections.json
```

在上述命令中，原顺序按 PDF 文字层提取，章节模式进一步识别中英文标题、空行和与原文字串对齐的排版块。重叠止于章节边界，页码和偏移始终指向同一页。章节识别依赖版式，未做 OCR、表格还原或跨栏重建。可通过 `list --db` 查看缺失文字的页码。

标注格式见[检索评测说明](evaluation.md)。`--datasets` 后可接多份 JSON，顺序对应报告的组号。每组必须标注索引内的全部文档哈希。`relevant` 为空对象表示没有依据。正例可用 `anchors` 为每个“文件名#页码”提供一段可在单个片段中回读的原文。对比实验应固定资料、问题、K 值、模型和上下文预算。不要用同一批调试题宣称独立验证结果。

## 本地模型对照

```powershell
python -m med_evidence embed --db local/evaluation/native.sqlite3 --model-dir local/encoder
python -m med_evidence.retrieval_benchmark --db local/evaluation/native.sqlite3 --datasets local/labels.json --models local --out local/evaluation/ranking.json
python -m med_evidence.retrieval_benchmark --db local/evaluation/native.sqlite3 --datasets local/labels.json --llm local/generator/model.gguf --out local/evaluation/answers.json
```

仅使用本地已有文件。向量和重排需要 `vector` 依赖及 `local/encoder`、`local/reranker` 下的 ONNX 和分词器。生成需要 `qa` 依赖。建议分开运行，避免模型争用 CPU。

- 基线按原问题使用 BM25。`+split` 对明确并列问题分路检索后交错合并。`+expand` 保留原查询首条，用有限同义词表和去除请求前缀的备选查询补充候选，优先保留不同页面。可单独在 `query`、`ask` 或 `serve` 配合 `--expand` 试用。
- 混合检索按 RRF 融合两路各 10 个候选，常数为 60。重排对融合后的查询与片段对重新打分。各方法从同一快照取得最多 K 个完整片段，共用 1,600 字符的上下文预算。默认 K 为 3。
- 只对有依据题计算 Recall@K、MRR@K 和 NDCG@K。每题的召回率为命中标注页所占比例，MRR 取首个正确排名的倒数。NDCG 采用二元相关性，重复页占排名但只获得一次增益。无依据题的空检索率单独报告。
- `--llm` 对 BM25 拆分结果执行本地单次问答。引用准确率的分母是返回的所有引用，分子要求原始片段完整一致、位于标注页，并在有原文标注时包含对应原文。无引用时为 null。另列无依据题误答、正确拒答、有依据题误拒和模型错误。命中原文不能证明推理正确。
- 延迟以毫秒记录，中位数取 P50，P95 取向上取整的排名。检索含问题拆分、排序和读取片段，问答还包含生成和校验。首轮推理可能包含冷启动。报告不含网络传输时间。

加上 `--workbench` 可让 `--llm` 走工作台单次问答的逐项核对、必要时补查、重新选证及弱引用折叠逻辑。检索分数仍按首次检索计算，引用分数针对最终主引用，补充来源不计分。此模式不含前端和会话路由耗时。

## 合成会诊回归

在安装 `api` 依赖、已启动本机模型服务并准备好含相关文献的本地索引后运行。无需启动网页。模型服务使用工作台的固定回环地址，不调用云端。

```powershell
python -m med_evidence.agent_benchmark --db local/evaluation/native.sqlite3 --out local/evaluation/agent.json
```

通过工作台同一导入接口上传四份合成 TXT，按实际分派结果组建会诊。遇到待确认的资料时停止，记录待确认数，保留零次追问。明确标题回退计入系统分派结果，单独列出的 `model_correct` 只计模型直接分对的份数。程序核对各条原文、五个角色、追问提示和编号冲突，并实际请求 PDF 导出，预期冲突版返回 HTTP 409。`setup.complete` 表示这条合成流程通过，追问结果单列。

13 个追问覆盖时间、原文、尺寸、工具、文献、补查、跨轮指代和超出范围的请求。工具选择准确率按预期工具与实际路由比对。任务成功还要求关键信息、引用和质控状态通过核验。固定措辞的回归题包含明确规则和模型分派，不能代表真实病例准确率或纯模型表现。若缺少相关文献，涉及背景检索的任务应失败。

在同一命令后加上 `--with-proposals` 可额外运行 12 个固定的影像工具建议场景，包含单工具、双工具、否定指令和染色不明。每个场景给出候选工具和任务描述，记录模型原始选择、限制核对后的结果与耗时。模型没有给出合法选项时将原始选择留空。此项仅核对建议，不授予执行权限，也不衡量分割效果。

#### 本地配套影像验证

在开发环境中按实际工作台地址设置 WORKBENCH_URL。将 PAIRED_THYROID_FOLDERS 设为 JSON 数组，每项是已经脱敏、确认配套的单独病例目录绝对路径。每个目录限一张甲状腺超声 JPG 或 PNG 和 2 至 16 个同规格 TIFF 图块。进入 web 后运行 `node tests/localPair.browser.mjs`。每例使用独立页面，按染色未确认处理。脚本记录初始科室、工具建议、执行情况、引用检查、追问路由和文献页码。必要时会把科室和工具选回超声测量，分析时请分别统计初始建议与人工指定。此脚本只用于本机测试，原始资料、诊断标签及截图均不随仓库分发。

#### 五角色文字验证

对同一公开病例准备临床、放射、超声、病理四份中文 TXT 摘要。此场景专门验证“影像涉及多个部位、存在取材记录、缺少统一目标与标本标识”的情况，四段材料来自同一来源。若有可配对的明确编号，请另设对应的预期结果。不要人为添加或删除编号。

将 CASE_TEXT_FILES 设为上述顺序的四个文件绝对路径组成的 JSON 数组，WORKBENCH_URL 指向本机工作台。进入 web 后运行 `node tests/fiveRoles.browser.mjs`。脚本记录初始分科是否正确，按所声明的材料顺序校正科室，然后检查意见交换、追加步骤、引用、归属限制和五轮追问。此例预期放射与超声均有部位和尺寸原文，临床与病理均有取材相关原文。脚本逐项核查六份回执的来源科室。其他材料的回执数量会随缺项和工具选择变化。文字验证不覆盖原始影像解码、模型分割或病理准确性。

另可运行 `node tests/receipts.browser.mjs`。脚本使用虚构的超声、病理和送检记录，在桌面查看回执，在窄屏追加原文，核对新版是否更新关联、旧提示是否消失、未确认时是否仍禁止导出。两项测试均需提前启动工作台和本机模型，无需下载新权重。
