import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from . import agent, library, measurement, qa, sessions
from .benchmark import compare
from .evaluation import evaluate
from .hybrid import HybridSearch, RRF_CONSTANT
from .index import search_index
from .inference import LocalEncoder, LocalReranker
from .manual import load
from .qa_evaluation import evaluate_qa
from .timed_chat import TimedChat
from .vectors import VectorSearch, embed


def main():
    parser = argparse.ArgumentParser(description="MedEvidence 本地检索")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("compare", help="对比英文基线与双语检索")
    serve = commands.add_parser("serve", help="启动本机 FastAPI 服务，浏览器访问 /docs")
    serve.add_argument("--port", type=int, default=8000, help="本地端口，默认 8000")
    serve.add_argument("--manage-dir", type=Path, help="启用本机文献管理，目录必须与索引一致")
    serve.add_argument("--catalog-seed", type=Path, help="按文件摘要初始化文献元数据的 JSON")
    serve.add_argument("--evaluation-report", type=Path, action="append",
                       help="本机评测报告，可重复指定，第一份默认展示")
    serve.add_argument("--update-encoder", type=Path, help="BM25 模式下同步维护本地向量的模型目录")
    serve.add_argument("--llm", type=Path, default=Path("local/generator/model.gguf"))
    serve.add_argument("--model-timeout", type=float, default=60, help="单次推理超时秒数，默认 60")
    serve.add_argument("--retries", type=int, choices=(0, 1, 2), default=1, help="Agent 整轮重试次数")
    search = commands.add_parser("search", help="检索指定 PDF")
    search.add_argument("pdf", type=Path)
    search.add_argument("query")
    search.add_argument("-k", type=int, default=3)
    read = commands.add_parser("open", help="按本次文档的引用 ID 查看原文")
    read.add_argument("pdf", type=Path)
    read.add_argument("evidence_id")
    sync = commands.add_parser("sync", help="将目录中的 PDF 增量同步到索引")
    sync.add_argument("directory", type=Path)
    sync.add_argument("--reading-order", choices=("visual", "native", "structured"), default="visual",
                      help="visual 按位置排序，native 保留原顺序，structured 按原顺序识别章节和段落")
    query = commands.add_parser("query", help="检索已同步的全部 PDF")
    query.add_argument("query")
    query.add_argument("-k", type=int, default=3)
    show = commands.add_parser("show", help="从索引回读引用原文")
    show.add_argument("evidence_id")
    listing = commands.add_parser("list", help="列出已同步的文件和切分设置")
    evaluation = commands.add_parser("evaluate", help="在已有索引上评测前 K 个片段覆盖的相关页")
    evaluation.add_argument("dataset", type=Path, help="JSON 格式的评测集")
    evaluation.add_argument("-k", type=int, default=3)
    evaluation.add_argument("--details", action="store_true", help="列出每题的标注页、实际排名及得分")
    ask = commands.add_parser("ask", help="基于已同步的文档回答问题并返回可回读的引用")
    measure = commands.add_parser("measure", help="统计二值掩膜前景像素，可选回读手册依据")
    measure.add_argument("mask", type=Path, help="8 位灰度 PNG，前景 255，背景 0")
    measure.add_argument("--shape", type=int, nargs=2, required=True, metavar=("HEIGHT", "WIDTH"),
                         help="源图像的高和宽")
    measure.add_argument("--spacing", type=float, nargs=2, metavar=("ROW", "COL"), help="行列间距，单位 mm")
    measure.add_argument("--explain", action="store_true", help="启用后续检索及模型参数，回读测量规则")
    measure.add_argument("-k", type=int, default=3, help="解释时检索的片段数")
    runner = commands.add_parser("agent", help="让本地模型选择回读和引用的片段，返回工具调用记录")
    runner.add_argument("--max-steps", type=int, default=5, help="包含首次检索在内的步骤上限")
    runner.add_argument("--read-batch", type=int, default=3, help="每步最多回读的片段数")
    runner.add_argument("--plan", action="store_true", help="按规则拆分双问题或改写弱匹配检索词")
    runner.add_argument("--session", help="指定本地会话名，省略时不读写历史")
    mode = runner.add_mutually_exclusive_group()
    mode.add_argument("--from-turn", type=int, help="明确接着指定轮次追问")
    mode.add_argument("--standalone", action="store_true", help="强制开始新话题")
    runner.add_argument("--memory-chars", type=int, help="允许带入的主题字符数，默认 160")
    for command in (runner, measure):
        command.add_argument("--model-timeout", type=float, help="单次推理超时秒数，指定后启用独立进程")
        command.add_argument("--retries", type=int, choices=(0, 1, 2), default=0,
                             help="整轮超时或断连的重试额度，默认 0")
        command.add_argument("--allow-page", type=int, action="append", dest="allow_pages",
                             help="只允许模型回读指定物理页，可重复指定，作用于索引中的每份文档")
    history = commands.add_parser("history", help="查看当前索引版本的本地会话记录")
    history.add_argument("session")
    history.add_argument("--answers", action="store_true", help="从当前索引重新读取历史回答的原文")
    history.add_argument("--limit", type=int, default=sessions.KEEP_TURNS, help="最近的轮次数")
    for command in (ask, runner):
        command.add_argument("question")
        command.add_argument("-k", type=int, default=3)
        command.add_argument("--policy", choices=qa.POLICIES, default="strict", help="引用匹配策略")
    check = commands.add_parser("evaluate-qa", help="用同一次模型输出比较问答引用和拒答策略")
    check.add_argument("dataset", type=Path, help="JSON 格式的问答评测集")
    check.add_argument("-k", type=int, default=3)
    check.add_argument("--details", action="store_true", help="逐题查看引用页、缺失短语和拒答原因")
    for command in (ask, check, runner, measure):
        command.add_argument("--llm", type=Path, default=Path("local/generator/model.gguf"),
                             help="本地指令模型路径，默认 local/generator/model.gguf")
        command.add_argument("--context-chars", type=int, default=1600, help="证据原文总字符数上限")
    ask.add_argument("--preview", action="store_true", help="仅查看送给生成模型的消息，不生成回答")
    ask.add_argument("--focus", action="store_true", help="将重复覆盖问题词的弱匹配页列为补充来源")
    ask.add_argument("--decompose", action="store_true", help="对复合问题分别检索并合并候选")
    ask.add_argument("--verify-parts", action="store_true", help="拆解后逐项核对，必要时补查和重新选证")
    build = commands.add_parser("embed", help="为已同步的片段生成本地向量")
    for command in (build, query, evaluation, ask, check, runner, measure, serve):
        command.add_argument("--model-dir", type=Path, required=command is build,
                             help="本地 ONNX 模型目录，检索时省略本参数使用 BM25")
    for command in (query, evaluation, ask, check, runner, measure, serve):
        command.add_argument("--expand", action="store_true", help="BM25 追加同义检索并优先展示不同页")
        command.add_argument("--min-score", type=float, help="向量余弦相似度下限，默认不过滤")
        command.add_argument("--hybrid", action="store_true", help="用 RRF 融合 BM25 和向量排名")
        command.add_argument("--rerank-dir", type=Path, help="对融合候选执行本地交叉编码重排序")
        command.add_argument("--candidates", type=int, help="混合检索每路候选数，默认取 10 和 k 的较大值")
        command.add_argument("--one-per-page", action="store_true", help="融合后每份文档的每页最多保留一条")
    for command in (sync, query, show, listing, evaluation, build, ask, check, runner, history, measure, serve):
        command.add_argument("--db", type=Path, default=Path("local/library.sqlite3"),
                             help="本地索引路径，默认 local/library.sqlite3")
    for command in (search, read, sync):
        command.add_argument("--chunk-size", type=int, default=400, help="片段长度上限，默认 400 字符")
        command.add_argument("--overlap", type=int, default=0, help="页内最多重叠的字符数，默认 0")
    args = parser.parse_args()
    if args.action == "compare":
        compare()
        return
    worker = None
    try:
        retrieve = search_index
        if args.action == "measure" and not args.explain and (
            args.model_timeout is not None or args.retries or args.allow_pages is not None
        ):
            parser.error("测量时使用推理限制或页码限制需要同时指定 --explain")
        if args.action == "agent" and args.session is None and (
            args.from_turn is not None or args.standalone or args.memory_chars is not None
        ):
            parser.error("会话参数需要同时指定 --session")
        # Reserve the Windows C++ runtime before importing the PNG decoder or ONNX.
        if args.action in ("agent", "measure") and args.model_timeout is not None:
            worker = TimedChat(args.llm, args.model_timeout)
            generator = worker
        elif args.action in ("ask", "evaluate-qa", "agent") or (args.action == "measure" and args.explain):
            generator = None if getattr(args, "preview", False) else qa.LocalChat(args.llm)
        if args.action == "measure":
            facts = measurement.measure(args.mask, args.shape, args.spacing)
            if not args.explain:
                print(json.dumps(dict(measurement=facts), ensure_ascii=False, indent=2))
                return
        if args.action in ("query", "evaluate", "ask", "evaluate-qa", "agent", "measure", "serve"):
            if args.rerank_dir and not args.hybrid:
                parser.error("--rerank-dir 需要同时指定 --hybrid 和 --model-dir")
            if not args.hybrid and (args.candidates is not None or args.one_per_page):
                parser.error("--candidates 和 --one-per-page 仅用于 --hybrid")
            if not args.model_dir and (args.hybrid or args.min_score is not None):
                parser.error("使用 --hybrid 或 --min-score 需要同时指定 --model-dir")
            if args.expand:
                if args.model_dir or getattr(args, "evaluation_report", None):
                    parser.error("--expand 仅用于 BM25 且不能搭配旧评测报告")
                from .multisearch import expanded_search
                retrieve = expanded_search
            if args.model_dir:
                vector = VectorSearch(LocalEncoder(args.model_dir), args.min_score)
                retrieve = vector
                if args.hybrid:
                    reranker = LocalReranker(args.rerank_dir) if args.rerank_dir else None
                    retrieve = HybridSearch(vector, args.candidates, one_per_page=args.one_per_page,
                                            reranker=reranker)
        if args.action == "serve":
            if args.evaluation_report and args.model_dir:
                parser.error("逐题对照使用 BM25，请勿同时指定 --model-dir")
            if not 1 <= args.port <= 65535:
                parser.error("端口必须为 1 到 65535 的整数")
            try:
                import uvicorn
                from .api import create_app
            except ImportError:
                parser.error('请安装服务依赖：python -m pip install ".[api]"')
            catalog = None
            if args.manage_dir:
                from .catalog import Catalog
                encoder = vector.encoder if args.model_dir else (
                    LocalEncoder(args.update_encoder) if args.update_encoder else None)
                catalog = Catalog(args.db, args.manage_dir, seed=args.catalog_seed, encoder=encoder)
            elif args.catalog_seed or args.update_encoder or args.evaluation_report:
                parser.error("请先指定 --manage-dir")
            app = create_app(args.db, args.llm, search=retrieve, timeout=args.model_timeout,
                             retries=args.retries, catalog=catalog, report=args.evaluation_report)
            uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
            return
        if args.action == "agent":
            options = dict(k=args.k, search=retrieve, context_chars=args.context_chars,
                           policy=args.policy, max_steps=args.max_steps,
                           read_batch=args.read_batch, plan=args.plan,
                           retries=args.retries, allow_pages=args.allow_pages)
            if args.session is None:
                result = agent.run(args.db, args.question, generator.complete, **options)
            else:
                result = sessions.chat(args.db, args.session, args.question, generator.complete,
                                       from_turn=args.from_turn, standalone=args.standalone,
                                       memory_chars=160 if args.memory_chars is None else args.memory_chars,
                                       **options)
        elif args.action == "measure":
            result = measurement.explain(args.db, facts, generator.complete, k=args.k,
                                         search=retrieve, context_chars=args.context_chars,
                                         retries=args.retries, allow_pages=args.allow_pages)
        elif args.action == "history":
            result = sessions.history(args.db, args.session, args.limit, answers=args.answers)
        elif args.action == "ask":
            result = qa.ask(args.db, args.question, generator, k=args.k, search=retrieve,
                            context_chars=args.context_chars, policy=args.policy, focus=args.focus,
                            decompose=args.decompose, verify_parts=args.verify_parts)
            result["policy"] = args.policy
        elif args.action == "evaluate-qa":
            result = evaluate_qa(args.db, args.dataset, generator, k=args.k, search=retrieve,
                                 context_chars=args.context_chars)
            if not args.details:
                del result["cases"]
        elif args.action == "embed":
            result = embed(args.db, LocalEncoder(args.model_dir))
        elif args.action == "evaluate":
            result = evaluate(args.db, args.dataset, args.k, search=retrieve)
            if not args.details:
                del result["cases"]
        elif args.action == "sync":
            result = library.sync(args.db, args.directory, chunk_size=args.chunk_size,
                                  overlap=args.overlap, reading_order=args.reading_order)
        elif args.action == "query":
            result = library.query(args.db, args.query, args.k, search=retrieve)
        elif args.action == "show":
            result = library.show(args.db, args.evidence_id)
        elif args.action == "list":
            result = library.documents(args.db)
        else:
            with closing(load(args.pdf, chunk_size=args.chunk_size, overlap=args.overlap)) as manual:
                if args.action == "search":
                    result = manual.search(args.query, args.k)
                else:
                    result = manual.open(args.evidence_id)
        if isinstance(retrieve, HybridSearch):
            result.update(method="rrf", model=retrieve.vector_search.encoder.key,
                          min_score=retrieve.vector_search.min_score, one_per_page=retrieve.one_per_page,
                          candidates=retrieve.depth(args.k), rrf_constant=RRF_CONSTANT)
            if retrieve.reranker is not None:
                result.update(method="rrf+rerank", reranker=retrieve.reranker.key)
        elif isinstance(retrieve, VectorSearch):
            result.update(method="cosine", model=retrieve.encoder.key, min_score=retrieve.min_score)
        elif getattr(args, "expand", False):
            result.update(method="bm25+expand")
    except ImportError:
        parser.error('请安装 PDF 依赖：python -m pip install ".[pdf]"')
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.error(str(exc))
    finally:
        if worker is not None:
            worker.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
