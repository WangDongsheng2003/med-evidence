# MedEvidence · 医学文献问答与影像测量工作台

**检索到正确的 PDF 页码，为什么回答仍会漏掉关键证据？** MedEvidence 可以从回答回到原文，也能逐题查看证据在哪一步丢失。它把医学文献检索、带引用的问答和二维掩膜测量放在同一个本机工作台中。

[快速启动](#快速启动) · [独立验证结果](#独立验证结果) · [完整使用手册](docs/guide.md) · [合成数据实验](docs/evaluation.md)

![MedEvidence 工作台中的独立验证结果，按题型区分原文覆盖与正确拒答](docs/validation.png)

## 快速启动

安装 Docker Compose 并启动 Linux 容器引擎。在仓库根目录执行以下命令，首次构建会获取基础镜像和依赖。

```sh
docker compose up -d --build --wait
```

打开 [本机工作台](http://127.0.0.1:8023/)。轻量版使用随仓库提供的[三页合成手册](examples/manual.pdf)，无需模型权重或 API 密钥。停止服务用 `docker compose down`，会话保留在本机数据卷中。

1. **先看原文。** 进入「知识检索」，搜索 `像素间距`，点击第一条结果，核对第 2 页原文与页内位置。
2. **再做测量。** 在「影像测量」上传 [32 × 32 测试掩膜](examples/mask.png)。高宽均为 32，间距留空时只有 100 个前景像素。把行列间距都设为 0.5 mm，重新测量得到 25 mm²。
3. **制造一次不一致。** 把源图像高宽改为 64，保留间距。像素数仍为 100，面积换算暂停。模型不参与数值计算。

4. **整理两次超声报告。** 打开[报告工具](http://127.0.0.1:8023/#reports)，载入两份合成示例，点击「复查对比」。按位置核对原文并确认配对，再导出 CSV 或 JSON。详见[报告工具使用说明](docs/guide.md#超声报告工具)。
5. **查看超声原图。** 打开[超声原图](http://127.0.0.1:8023/#ultrasound)，选择脱敏 PNG 或 JPG，在浏览器中[手动量距](docs/guide.md#超声原图量距)或导入等尺寸二值掩膜。配置本机模型后，可框选区域进行[候选分割](docs/guide.md#结节候选分割)，调节阈值、补画或擦除后导出原图尺寸的掩膜。
6. **核对几何测量。** 分割或导入掩膜后，图片下方会[自动测量](docs/guide.md#候选区域自动测量)最大连通区域。多块前景可点选切换。编辑轮廓时结果随之更新，可导出含径线端点、选区和标定信息的 JSON。
7. **查看影像特征。** [特征面板](docs/guide.md#候选区域影像特征)显示当前区域的形状、灰度分布和边界灰度差。可逐一查看亮点附近的原图，特征随测量结果一起导出。

<details>
<summary>查看掩膜测量和原文回读截图</summary>

![默认的 256 × 256 合成掩膜与测量结果](docs/workbench.png)

![第 2 页的原文回读结果](docs/evidence.png)

</details>

| 希望体验的功能 | 运行方式 |
| --- | --- |
| 搜索手册、回读原文、测量掩膜 | 上面的 Docker 轻量版，或[命令行](docs/guide.md#快速体验) |
| 抽取式问答、多轮 Agent、测量依据 | [Docker 模型版](docs/guide.md#用-docker-运行工作台)，只读挂载自行准备的 GGUF 文件 |
| 管理自己的文献、使用可选云端问答、加载评测报告 | [本机管理模式](docs/guide.md#本机文献管理)，需要另行准备资料和报告 |
| 比较向量检索、混合检索与重排 | [本机检索实验](docs/guide.md#可选的本地向量检索)，使用本地 ONNX 模型 |

## 一次问答如何找到证据

```mermaid
flowchart LR
    A[文本型 PDF] --> B[逐页切分与偏移记录]
    B --> C[(SQLite 索引)]
    Q[用户问题] --> D[分路检索]
    C --> D
    D --> E[候选片段与编号]
    E --> F[逐项检查与模型选证]
    F -->|有遗漏| G[补查或重新选证]
    G --> H[引用校验]
    F --> H
    H -->|通过| I[原文与页码]
    H -->|依据不足| J[拒答]
```

上图展示本地单次问答。对于明确的并列问题，系统最多拆出三项。缺少候选时仅对该项补查，漏选时只让模型复核一个候选。最终引用必须能按编号回读，文件哈希、页码和片段位置用于追溯来源。多轮 Agent 另有工具权限、步数与超时限制。

## 独立验证结果

固定 6 份甲状腺超声文献、1,117 个片段和本地模型，用 30 道未参与前期调试的中英文新题做了一次验证。18 道有完整依据，另有 12 道应拒答。下表的页召回率按每道有依据题分别计算后取平均。

| 检索方案 | 页召回率@3 | 主引用覆盖全部指定原文 | 正确拒答 |
| --- | ---: | ---: | ---: |
| BM25 | 83.3% | 10/18 | 10/12 |
| 向量检索 | 33.3% | 未测 | 未测 |
| RRF 融合 | 72.2% | 8/18 | 10/12 |
| RRF 融合加重排 | 86.1% | 未测 | 未测 |

**一个失败案例。** 问题同时要求两份文档里的信息。两种问答方案都引用了正确页面，但都漏掉其中一页的形状选项。只检查页码会把这道题算作完整命中。另有两道全无依据题在两种方案下都出现了误答。

[查看实验设计和限制](docs/validation.md) · [用自己的题集验证](docs/guide.md#用新题做独立验证)

## 从哪里读代码

| 模块 | 入口 |
| --- | --- |
| 逐页切分与增量索引 | [manual.py](med_evidence/manual.py) · [library.py](med_evidence/library.py) |
| BM25、向量、RRF 与交叉编码器 | [index.py](med_evidence/index.py) · [hybrid.py](med_evidence/hybrid.py) |
| 分路检索、选证与拒答 | [multisearch.py](med_evidence/multisearch.py) · [qa.py](med_evidence/qa.py) · [support.py](med_evidence/support.py) |
| 工具调用与多轮状态 | [agent.py](med_evidence/agent.py) · [sessions.py](med_evidence/sessions.py) |
| FastAPI、SSE 与 React | [api.py](med_evidence/api.py) · [streaming.py](med_evidence/streaming.py) · [工作台](web/src/main.jsx) |
| 评测、分组与部署检查 | [experiment.py](med_evidence/experiment.py) · [holdout.py](med_evidence/holdout.py) · [check.py](deploy/check.py) |

**使用范围**　单用户研究演示，默认仅在本机访问。自动分割需要自行配置兼容的权重，输出仅供核对，不提供临床诊断。文献、模型、个人会话及原始评测报告均不随仓库发布。启用可选云端问答前，请检查将要发送的内容。
