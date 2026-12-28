"""Persist a snapshot of one directory of trusted PDFs."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from time import perf_counter

from .hybrid import FusedMatch, RerankedMatch
from .index import FTS_SCHEMA, search_index, terms
from .manual import LIMIT, check_window, extract_passages

_SCHEMA = (
    """CREATE TABLE med_evidence_v1(root TEXT, chunk_size INTEGER, overlap INTEGER,
                                   reading_order TEXT NOT NULL DEFAULT 'visual')""",
    "CREATE TABLE documents(hash TEXT PRIMARY KEY, empty_pages TEXT NOT NULL)",
    "CREATE TABLE sources(name TEXT PRIMARY KEY, hash TEXT NOT NULL REFERENCES documents)",
    "CREATE INDEX source_hash ON sources(hash)",
    """CREATE TABLE chunks(
        id INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL,
        hash TEXT NOT NULL REFERENCES documents ON DELETE CASCADE,
        page INTEGER, start INTEGER, end INTEGER, text TEXT NOT NULL)""",
    "CREATE INDEX chunk_hash ON chunks(hash)",
    FTS_SCHEMA,
    """CREATE TRIGGER remove_terms AFTER DELETE ON chunks BEGIN
        DELETE FROM passages WHERE rowid = old.id;
    END""",
)


@contextmanager
def _snapshot(path: Path, *, mode="ro"):
    if mode == "rwc":
        path.parent.mkdir(parents=True, exist_ok=True)
    elif not path.is_file():
        raise ValueError("索引不存在，请先执行 sync")
    uri = path.resolve().as_uri() + "?mode=" + mode
    with closing(sqlite3.connect(uri, uri=True)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        # Keep search results and their citations on the same database snapshot.
        db.execute("BEGIN" if mode == "ro" else "BEGIN IMMEDIATE")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        if mode == "rwc" and not tables:
            for statement in _SCHEMA:
                db.execute(statement)
        elif "med_evidence_v1" not in tables:
            raise ValueError("索引格式不匹配，请指定新的 --db 路径并执行 sync")
        yield db


def _insert(db, raw, digest, chunk_size, overlap, reading_order):
    passages, empty = extract_passages(raw, digest, chunk_size, overlap, reading_order=reading_order)
    db.execute("INSERT INTO documents VALUES (?, ?)", (digest, json.dumps(empty)))
    for p in passages.values():
        row = db.execute(
            "INSERT INTO chunks(ref, hash, page, start, end, text) VALUES (?,?,?,?,?,?)",
            (p.evidence_id, digest, p.page, p.start, p.end, p.text),
        )
        db.execute("INSERT INTO passages(rowid, ref, terms) VALUES (?, ?, ?)",
                   (row.lastrowid, p.evidence_id, " ".join(terms(p.text))))


def sync(path: Path, directory: Path, *, chunk_size=400, overlap=0, reading_order="visual") -> dict:
    started = perf_counter()
    check_window(chunk_size, overlap)
    if reading_order not in ("visual", "native", "structured"):
        raise ValueError("未知的 PDF 阅读顺序")
    root = directory.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("请指定 PDF 目录")
    if path.suffix.lower() == ".pdf":
        raise ValueError("请将索引与 PDF 文件分开保存")
    with _snapshot(path, mode="rwc") as db:
        # Older snapshots used visual order exclusively. Migrate on write so
        # existing read-only databases and their session versions stay valid.
        if not any(row[1] == "reading_order" for row in db.execute("PRAGMA table_info(med_evidence_v1)")):
            db.execute("ALTER TABLE med_evidence_v1 ADD COLUMN reading_order TEXT NOT NULL DEFAULT 'visual'")
        config = db.execute("SELECT root, chunk_size, overlap, reading_order FROM med_evidence_v1").fetchone()
        if config and Path(config[0]) != root:
            raise ValueError("索引已绑定其他目录，请为当前目录指定新的 --db 路径")
        old = dict(db.execute("SELECT name, hash FROM sources"))
        rebuild = bool(config and config[1:] != (chunk_size, overlap, reading_order))
        if rebuild:
            db.execute("DELETE FROM sources")
            db.execute("DELETE FROM documents")
            db.execute("DELETE FROM med_evidence_v1")
        if not config or rebuild:
            db.execute("INSERT INTO med_evidence_v1 VALUES (?, ?, ?, ?)",
                       (str(root), chunk_size, overlap, reading_order))

        known = {r[0] for r in db.execute("SELECT hash FROM documents")}
        current = {}
        parsed = 0
        for file in sorted(root.iterdir()):
            if file.suffix.lower() != ".pdf" or file.is_symlink() or not file.is_file():
                continue
            with file.open("rb") as stream:
                raw = stream.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError(f"{file.name} 超出 24 MiB 限制")
            digest = sha256(raw).hexdigest()
            if digest not in known:
                try:
                    _insert(db, raw, digest, chunk_size, overlap, reading_order)
                except (ValueError, RuntimeError) as exc:
                    raise ValueError(f"无法解析 {file.name}，同步已取消") from exc
                known.add(digest)
                parsed += 1
            current[file.name] = digest
            if rebuild or old.get(file.name) != digest:
                db.execute("INSERT OR REPLACE INTO sources VALUES (?, ?)", (file.name, digest))

        # Remove orphans only after renames and duplicate files have been resolved.
        removed = old.keys() - current.keys()
        db.executemany("DELETE FROM sources WHERE name = ?", ((name,) for name in removed))
        db.execute("DELETE FROM documents WHERE hash NOT IN (SELECT hash FROM sources)")
        updated = sum(old[name] != current[name] for name in old.keys() & current.keys())
        added = len(current.keys() - old.keys())
        unique = len(set(current.values()))
    return dict(files=len(current), unique=unique, added=added, updated=updated,
                removed=len(removed), unchanged=len(current) - added - updated,
                rebuilt=rebuild, parsed=parsed, reused=unique - parsed,
                sync_ms=round((perf_counter() - started) * 1000, 3))


def _settings(db):
    # Preserve the original metadata format for visual order, including
    # read-only snapshots created before the reading_order column existed.
    row = db.execute("SELECT * FROM med_evidence_v1")
    config = dict(zip((field[0] for field in row.description), row.fetchone()))
    result = dict(chunk_size=config["chunk_size"], overlap=config["overlap"])
    if config.get("reading_order", "visual") != "visual":
        result["reading_order"] = config["reading_order"]
    return result


def documents(path: Path) -> dict:
    with _snapshot(path) as db:
        rows = db.execute("""SELECT name, hash, empty_pages FROM sources
                             JOIN documents USING(hash) ORDER BY name""")
        files = [dict(document=name, sha256=digest, pages_without_text=json.loads(empty))
                 for name, digest, empty in rows]
        return dict(**_settings(db), files=files)


class EvidenceNotFound(ValueError):
    """No matching passage in this snapshot."""


def _quote(db, evidence_id):
    row = db.execute("SELECT hash, page, start, end, text FROM chunks WHERE ref = ?",
                     (evidence_id,)).fetchone()
    if row is None:
        raise EvidenceNotFound("引用不存在或文档版本已变化，请重新检索")
    digest, page, start, end, text = row
    names = db.execute("SELECT name FROM sources WHERE hash = ? ORDER BY name", (digest,))
    return dict(sources=[r[0] for r in names], sha256=digest, evidence_id=evidence_id,
                page=page, start=start, end=end, text=text)


def show(path: Path, evidence_id: str) -> dict:
    with _snapshot(path) as db:
        return _quote(db, evidence_id)


def _hits(db, text, k, search):
    hits = []
    for match in search(db, text, k):
        quote = _quote(db, match.key)
        hit = dict(sources=quote["sources"], evidence_id=match.key,
                   page=quote["page"], snippet=quote["text"][:160], score=match.score)
        if isinstance(match, FusedMatch):
            hit.update(bm25_rank=match.bm25_rank, vector_rank=match.vector_rank)
        if isinstance(match, RerankedMatch):
            hit.update(rrf_rank=match.rrf_rank, rrf_score=match.rrf_score)
        hits.append(hit)
    return hits


def query(path: Path, text: str, k: int = 3, *, search=search_index) -> dict:
    started = perf_counter()
    with _snapshot(path) as db:
        hits = _hits(db, text, k, search)
    return dict(hits=hits, query_ms=round((perf_counter() - started) * 1000, 3))
