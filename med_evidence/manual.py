"""Page-preserving text extraction for a single trusted local PDF."""
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import re

from .index import Index

LIMIT = 24 * 1024 * 1024
# Scan the full page so even a decimal straddling a window edge is recognized.
_MARKERS = re.compile(r"(?<!\d)\d+\.\d+|(?P<stop>[\n。！？.!?])")


def check_window(limit: int, overlap: int):
    if type(limit) is not int or limit < 1:
        raise ValueError("片段长度必须是正整数")
    if type(overlap) is not int or not 0 <= overlap < limit:
        raise ValueError("重叠字符数必须是非负整数，且小于片段长度")


def spans(text: str, limit: int = 400, *, overlap: int = 0, paragraphs=()):
    """Yield page offsets. Overlap is a maximum, subordinate to decimal integrity."""
    check_window(limit, overlap)
    markers = _MARKERS.finditer(text)
    marker = next(markers, None)
    decimals = deque()
    start = 0
    covered = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            preferred = None
            while marker is not None and marker.end() <= end:
                if marker.lastgroup is None:
                    if overlap:
                        decimals.append(marker.span())
                elif marker.start() >= start + limit // 2:
                    preferred = marker.end()
                marker = next(markers, None)
            boundary = bisect_right(paragraphs, end)
            if boundary and paragraphs[boundary - 1] > start + limit // 2:
                end = paragraphs[boundary - 1]
            elif preferred is not None:
                end = preferred
            elif marker is not None and start < marker.start() < end:
                # Only a decimal can cross the edge. Never move back to start:
                # a number longer than the limit must still make progress.
                end = marker.start()
        if text[covered:end].strip():
            yield start, end
        if end == len(text):
            break
        covered = end
        start = max(start + 1, end - overlap)
        # Reserve space for a decimal deferred to the next window.
        if marker is not None and marker.start() <= end < marker.end():
            start = max(start, min(end, marker.end() - limit))
        # Never start on the fractional part of an already indexed number.
        while decimals and decimals[0][1] <= start:
            decimals.popleft()
        if decimals and decimals[0][0] < start:
            start = decimals[0][1]


_HEADING = re.compile(
    r"(?m)^[ \t]*(?:第[零一二三四五六七八九十百\d]+[章节篇]|[一二三四五六七八九十]+、"
    r"|(?:chapter|section)[ \t]+\d+\b|\d{1,2}(?:\.\d{1,2}){1,3}[ \t]+"
    r"(?!(?:mm|cm|mg|ml|kg|mL|μm|mmol)\b)(?=[^\W\d_]))"
    r"[^\n。！？；]{0,54}[ \t]*$", re.I)


def structured_spans(page, text, limit, overlap):
    """Keep native offsets. Only aligned PDF blocks may influence a break."""
    starts = {0, len(text)}
    starts.update(m.start() for m in _HEADING.finditer(text))
    breaks = {m.end() for m in re.finditer(r"\n[ \t]*\n+", text)}
    cursor = 0
    for block in page.get_text("blocks", sort=False):
        if block[6] != 0 or not block[4].strip():
            continue
        pos = text.find(block[4], cursor)
        if pos >= 0:
            cursor = pos + len(block[4])
            if text[cursor - 1] == "\n":
                breaks.add(cursor)
    sections = sorted(starts)
    boundaries = sorted(breaks)
    for left, right in zip(sections, sections[1:]):
        offsets = [p - left for p in boundaries[bisect_right(boundaries, left):bisect_right(boundaries, right)]]
        for a, b in spans(text[left:right], limit, overlap=overlap, paragraphs=offsets):
            yield left + a, left + b


@dataclass(frozen=True)
class Passage:
    evidence_id: str
    page: int
    start: int
    end: int
    text: str


def extract_passages(raw: bytes, version: str, chunk_size: int, overlap: int, *,
                     reading_order="visual"):
    """Extract page offsets and citations without creating a search index."""
    import pymupdf

    if reading_order not in ("visual", "native", "structured"):
        raise ValueError("未知的 PDF 阅读顺序")
    passages = {}
    empty_pages = []
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        if not pdf.is_pdf or pdf.needs_pass or len(pdf) > 500:
            raise ValueError("Expected an unlocked PDF of at most 500 pages")
        for number, page in enumerate(pdf, 1):
            # Some journal PDFs already store complete columns in order.
            # Sorting those lines by height would interleave unrelated paragraphs.
            text = page.get_text("text", sort=reading_order == "visual")
            if not text.strip():
                empty_pages.append(number)
            windows = (structured_spans(page, text, chunk_size, overlap) if reading_order == "structured"
                       else spans(text, chunk_size, overlap=overlap))
            for start, end in windows:
                part = text[start:end]
                # Bind the reference to both the original bytes and the extracted text.
                digest = sha256(part.encode()).hexdigest()[:16]
                key = f"{version[:24]}-{number}-{start}-{end}-{digest}"
                passages[key] = Passage(key, number, start, end, part)
    return passages, empty_pages


class Manual:
    def __init__(self, raw: bytes, name: str, *, chunk_size=400, overlap=0):
        check_window(chunk_size, overlap)
        if len(raw) > LIMIT:
            raise ValueError("PDF exceeds 24 MiB")
        self.name = name
        self.version = sha256(raw).hexdigest()
        self.passages, self.empty_pages = extract_passages(raw, self.version, chunk_size, overlap)
        self.index = Index((k, p.text) for k, p in self.passages.items())

    def close(self):
        self.index.close()

    def search(self, query: str, k: int = 3) -> dict:
        hits = []
        for hit in self.index.search(query, k):
            p = self.passages[hit.key]
            hits.append(dict(evidence_id=p.evidence_id, page=p.page,
                             snippet=p.text[:160], score=hit.score))
        return dict(document=self.name, sha256=self.version,
                    pages_without_text=self.empty_pages, hits=hits)

    def open(self, evidence_id: str) -> dict:
        if not isinstance(evidence_id, str) or evidence_id not in self.passages:
            raise ValueError("引用不存在或文档版本已变化，请重新检索")
        p = self.passages[evidence_id]
        return dict(document=self.name, sha256=self.version, evidence_id=p.evidence_id,
                    page=p.page, start=p.start, end=p.end, text=p.text)


def load(path, *, chunk_size=400, overlap=0):
    with path.open("rb") as stream:
        return Manual(stream.read(LIMIT + 1), path.name, chunk_size=chunk_size, overlap=overlap)
