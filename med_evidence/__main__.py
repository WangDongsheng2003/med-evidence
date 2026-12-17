import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from . import library
from .benchmark import compare
from .evaluation import evaluate
from .manual import load


def main():
    parser = argparse.ArgumentParser(description="MedEvidence 本地检索")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("compare", help="对比英文基线与双语检索")
    search = commands.add_parser("search", help="检索指定 PDF")
    search.add_argument("pdf", type=Path)
    search.add_argument("query")
    search.add_argument("-k", type=int, default=3)
    read = commands.add_parser("open", help="按本次文档的引用 ID 查看原文")
    read.add_argument("pdf", type=Path)
    read.add_argument("evidence_id")
    sync = commands.add_parser("sync", help="将目录中的 PDF 增量同步到索引")
    sync.add_argument("directory", type=Path)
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
    for command in (sync, query, show, listing, evaluation):
        command.add_argument("--db", type=Path, default=Path("local/library.sqlite3"),
                             help="本地索引路径，默认 local/library.sqlite3")
    for command in (search, read, sync):
        command.add_argument("--chunk-size", type=int, default=400, help="片段长度上限，默认 400 字符")
        command.add_argument("--overlap", type=int, default=0, help="页内最多重叠的字符数，默认 0")
    args = parser.parse_args()
    if args.action == "compare":
        compare()
        return
    try:
        if args.action == "evaluate":
            result = evaluate(args.db, args.dataset, args.k)
            if not args.details:
                del result["cases"]
        elif args.action == "sync":
            result = library.sync(args.db, args.directory, chunk_size=args.chunk_size,
                                  overlap=args.overlap)
        elif args.action == "query":
            result = library.query(args.db, args.query, args.k)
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
    except ImportError:
        parser.error('请安装 PDF 依赖：python -m pip install ".[pdf]"')
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
