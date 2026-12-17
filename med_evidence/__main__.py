import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .benchmark import compare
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
    for command in (search, read):
        command.add_argument("--chunk-size", type=int, default=400, help="片段长度上限，默认 400 字符")
        command.add_argument("--overlap", type=int, default=0, help="页内最多重叠的字符数，默认 0")
    args = parser.parse_args()
    if args.action == "compare":
        compare()
        return
    try:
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
