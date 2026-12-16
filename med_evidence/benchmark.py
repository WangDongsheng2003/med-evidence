"""Small, deterministic smoke test for bilingual search."""
from contextlib import closing

from .index import Index

SECTIONS = [
    ("S1", "输出字段说明：AreaPixels 表示前景像素总数。"),
    ("S2", "空间信息：PixelSpacing 表示行列像素间距。"),
    ("S3", "几何检查：核对掩膜尺寸和源图像宽度。"),
    ("S4", "版本记录：存档时检查手册版本和物理页码。"),
]
QUESTIONS = [
    ("前景像素总数", "S1"),
    ("pixelspacing", "S2"),
    ("行列像素间距", "S2"),
    ("掩膜尺寸", "S3"),
    ("手册版本", "S4"),
    ("费用报销", None),
]


def compare():
    for flag, mode in [(False, "仅英文和数字"), (True, "中英文混合")]:
        print(mode)
        with closing(Index(SECTIONS, bilingual=flag)) as index:
            for query, expected in QUESTIONS:
                hits = index.search(query, 1)
                found = hits[0].key if hits else None
                print(f"  {query} ｜ 期望 {expected or '空'} ｜ 实际 {found or '空'}")
