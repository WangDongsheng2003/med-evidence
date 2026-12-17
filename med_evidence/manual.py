"""Page-preserving text extraction for a single trusted local PDF."""
from dataclasses import dataclass
from hashlib import sha256
import re

from .index import Index

LIMIT = 24 * 1024 * 1024
# Scan the full page so even a decimal straddling a window edge is recognized.
_MARKERS = re.compile(r"(?<!\d)\d+\.\d+|(?P<stop>[\n。！？.!?])")


def spans(text: str, limit: int = 400):
    """Prefer sentence breaks, keeping decimals intact when they fit the limit."""
    if limit < 1:
        raise ValueError("片段长度必须大于零")
    markers = _MARKERS.finditer(text)
    marker = next(markers, None)
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            preferred = None
            while marker is not None and marker.end() <= end:
                if marker.lastgroup == "stop" and marker.start() >= start + limit // 2:
                    preferred = marker.end()
                marker = next(markers, None)
            if preferred is not None:
                end = preferred
            elif marker is not None and start < marker.start() < end:
                # Only a decimal can cross the edge. Never move back to start:
                # a number longer than the limit must still make progress.
                end = marker.start()
        if text[start:end].strip():
            yield start, end
        start = end


@dataclass(frozen=True)
class Passage:
    evidence_id: str
    page: int
    start: int
    end: int
    text: str


class Manual:
    def __init__(self, raw: bytes, name: str):
        import pymupdf

        if len(raw) > LIMIT:
            raise ValueError("PDF exceeds 24 MiB")
        self.name = name
        self.version = sha256(raw).hexdigest()
        self.passages = {}
        self.empty_pages = []
        with pymupdf.open(stream=raw, filetype="pdf") as pdf:
            if not pdf.is_pdf or pdf.needs_pass or len(pdf) > 500:
                raise ValueError("Expected an unlocked PDF of at most 500 pages")
            for number, page in enumerate(pdf, 1):
                text = page.get_text("text", sort=True)
                if not text.strip():
                    self.empty_pages.append(number)
                for start, end in spans(text):
                    part = text[start:end]
                    # Bind the reference to both the original bytes and the extracted text.
                    digest = sha256(part.encode()).hexdigest()[:16]
                    key = f"{self.version[:24]}-{number}-{start}-{end}-{digest}"
                    self.passages[key] = Passage(key, number, start, end, part)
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


def load(path):
    with path.open("rb") as stream:
        return Manual(stream.read(LIMIT + 1), path.name)
