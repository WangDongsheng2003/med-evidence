"""Opt-in local PDF management. No request may choose a directory or index."""
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse

from . import library
from .manual import LIMIT
from .vectors import embed_snapshot


class Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=300)
    collection: str = Field(default="默认知识库", min_length=1, max_length=64)
    kind: str = Field(default="其他", min_length=1, max_length=64)
    organization: str = Field(default="", max_length=240)
    year: int | None = Field(default=None, ge=1000, le=2999)
    doi: str = Field(default="", max_length=200)
    language: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=1000)


def _filename(name):
    if (not name or len(name) > 180 or len(name.encode()) > 240
            or name.startswith((".", " ")) or not name.lower().endswith(".pdf")
            or re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
            or re.fullmatch(r"con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]", name.split(".")[0].strip(), re.I)):
        raise HTTPException(422, "请使用有效的 PDF 文件名，不含路径或特殊字符")
    return name


def _read_upload(file):
    _filename(file.filename)
    raw = file.file.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise HTTPException(413, "PDF 不能超过 24 MiB")
    if not raw.startswith(b"%PDF-"):
        raise HTTPException(422, "文件没有有效的 PDF 标识")
    return raw


def _source(db, key):
    names = [s[0] for s in db.execute("SELECT name FROM sources WHERE hash=?", (key,))]
    if not names:
        raise HTTPException(404, "文献已变化，请刷新列表")
    if len(names) != 1:
        raise HTTPException(409, "此文献有多个同内容文件，请先在本机整理后再同步")
    return _filename(names[0])


def scope_keys(db, collection, source):
    return [r[0] for r in db.execute(
        """SELECT hash FROM catalog WHERE (?='' OR hash=?)
           AND (?='' OR json_extract(metadata, '$.collection')=?)""",
        (source, source, collection, collection))]


def restrict(search, collection, source):
    """Resolve the filter on the very same SQLite snapshot as the ranking."""
    if not (source or collection):
        return search

    def scoped(db, query, k):
        keys = scope_keys(db, collection, source)
        if not keys:
            return []
        return search(db, query, k, scope=json.dumps(keys))
    scoped.one_per_page = getattr(search, "one_per_page", False)
    scoped.candidates = getattr(search, "candidates", None)
    return scoped


class Catalog:
    def __init__(self, path, folder, *, encoder=None, seed=None):
        self.path = path
        self.folder = folder.resolve(strict=True)
        self.encoder = encoder
        self.lock = Lock()
        defaults = {}
        if seed:
            for item in json.loads(seed.read_text(encoding="utf-8-sig")):
                values = {k: item[k] for k in Metadata.model_fields if item.get(k) is not None}
                defaults[item["sha256"]] = Metadata(**values)
        # An already populated catalog needs no writes on workbench startup.
        with library._snapshot(path) as db:
            self._check_root(db)
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='catalog'").fetchone():
                missing = db.execute("""SELECT 1 FROM sources LEFT JOIN catalog USING(hash)
                                        WHERE catalog.hash IS NULL LIMIT 1""").fetchone()
                if not missing:
                    return
        with library._snapshot(path, mode="rw") as db:
            self._check_root(db)
            db.execute("""CREATE TABLE IF NOT EXISTS catalog(
                       hash TEXT PRIMARY KEY REFERENCES documents ON DELETE CASCADE,
                       metadata TEXT NOT NULL)""")
            for name, key in db.execute("SELECT name, hash FROM sources ORDER BY name"):
                meta = defaults.get(key) or Metadata(title=Path(name).stem[:300] or "未命名")
                db.execute("INSERT OR IGNORE INTO catalog VALUES (?,?)", (key, meta.model_dump_json()))

    def _check_root(self, db):
        bound, = db.execute("SELECT root FROM med_evidence_v1").fetchone()
        if Path(bound) != self.folder or self.folder.resolve() != self.folder:
            raise ValueError("管理目录与索引不一致")

    def listing(self):
        with library._snapshot(self.path) as db:
            vectors = db.execute("SELECT 1 FROM sqlite_master WHERE name='embeddings'").fetchone()
            vector_count = ("(SELECT count(*) FROM embeddings e JOIN chunks x ON e.chunk_id=x.id "
                            "WHERE x.hash=d.hash)" if vectors else "0")
            rows = db.execute(f"""SELECT d.hash, min(s.name), c.metadata, d.empty_pages,
                (SELECT count(DISTINCT page) FROM chunks WHERE hash=d.hash),
                (SELECT count(*) FROM chunks WHERE hash=d.hash), {vector_count}
                FROM documents d JOIN sources s USING(hash) JOIN catalog c USING(hash)
                GROUP BY d.hash ORDER BY min(s.name)""")
            docs = []
            for key, name, metadata, empty, pages, chunks, encoded in rows:
                missing = json.loads(empty)
                docs.append(dict(id=key, file=name, **json.loads(metadata), pages=pages + len(missing),
                                 empty_pages=missing, chunks=chunks, vectors=encoded))
            return dict(documents=docs, vector_updates=self.encoder is not None, **library._settings(db))

    def change(self, *, old=None, upload=None, meta=None):
        if not self.lock.acquire(blocking=False):
            raise HTTPException(409, "正在处理另一份文献，请稍后再试")
        try:
            return self._change(old, upload, meta)
        finally:
            self.lock.release()

    def _change(self, old, upload, meta):
        raw = _read_upload(upload) if upload else None
        key = sha256(raw).hexdigest() if raw else None
        encoded = 0
        # Stage bytes before exposing the new file. If SQL commit fails,
        # restore the previous file as well as rolling back its index.
        with ExitStack() as rollback, ExitStack() as cleanup:
            with library._snapshot(self.path, mode="rw") as db:
                self._check_root(db)
                name = _source(db, old) if old else _filename(upload.filename)
                target = self.folder / name
                if target.is_symlink():
                    raise HTTPException(409, "不支持符号链接")
                if old:
                    if (not target.is_file() or target.stat().st_size > LIMIT
                            or sha256(target.read_bytes()).hexdigest() != old):
                        raise HTTPException(409, "文件已在磁盘上改变，请重启服务同步")
                    if raw and not meta:
                        meta = Metadata.model_validate_json(db.execute(
                            "SELECT metadata FROM catalog WHERE hash=?", (old,)).fetchone()[0])
                elif target.exists() or db.execute("SELECT 1 FROM sources WHERE name=?", (name,)).fetchone():
                    raise HTTPException(409, "文件名已存在，请改名或使用替换功能")
                if raw:
                    if db.execute("SELECT 1 FROM documents WHERE hash=?", (key,)).fetchone():
                        raise HTTPException(409, "相同内容已入库，无需重复上传")
                    try:
                        library._insert(db, raw, key, **({"reading_order": "visual"} | library._settings(db)))
                    except (ValueError, RuntimeError) as exc:
                        raise HTTPException(422, "无法解析，请检查 PDF 是否加密、损坏或超过 500 页") from exc
                    if not db.execute("SELECT 1 FROM chunks WHERE hash=?", (key,)).fetchone():
                        raise HTTPException(422, "未提取到文字，请先为扫描件做 OCR")
                    db.execute("INSERT INTO catalog VALUES (?,?)", (key, meta.model_dump_json()))
                if old:
                    db.execute("DELETE FROM sources WHERE hash=?", (old,))
                    db.execute("DELETE FROM documents WHERE hash=?", (old,))
                if raw:
                    db.execute("INSERT INTO sources VALUES (?,?)", (name, key))
                    if self.encoder is not None:
                        encoded = embed_snapshot(db, self.encoder)["encoded"]
                    with NamedTemporaryFile(dir=self.folder, suffix=".part", delete=False) as stream:
                        staged = Path(stream.name)
                        cleanup.callback(staged.unlink, missing_ok=True)
                        stream.write(raw)
                if old:
                    archive = self.folder / ".versions"
                    archive.mkdir(exist_ok=True)
                    if archive.resolve() != archive:
                        raise HTTPException(409, "归档目录无效")
                    version = archive / uuid4().hex
                    version.mkdir()
                    if target.is_symlink() or sha256(target.read_bytes()).hexdigest() != old:
                        raise HTTPException(409, "文件已变化，请重新同步")
                    target.rename(version / name)
                    rollback.callback((version / name).rename, target)
                if raw:
                    # Never overwrite an unexpected file with the same name.
                    os.link(staged, target)
                    rollback.callback(target.unlink)
            rollback.pop_all()
        return dict(id=key, encoded=encoded, archived=bool(old))


def mount(app, catalog):
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def local_only(request, call_next):
        if request.url.path.startswith(("/documents", "/qa/")):
            origin = request.headers.get("origin")
            if ((origin and origin != str(request.base_url).rstrip("/"))
                    or (request.method != "GET" and request.headers.get("x-med-evidence") != "local")):
                return JSONResponse({"detail": "请从本机工作台操作"}, status_code=403)
        return await call_next(request)

    router = APIRouter(prefix="/documents", tags=["本机文献"])

    @router.get("")
    def listing():
        return catalog.listing()

    @router.get("/{key}/chunks")
    def chunks(key: str, offset: int = 0, page: int | None = None):
        if offset < 0 or (page is not None and page < 1):
            raise HTTPException(422, "页码或偏移无效")
        with library._snapshot(catalog.path) as db:
            if not db.execute("SELECT 1 FROM documents WHERE hash=?", (key,)).fetchone():
                raise HTTPException(404, "文献已变化")
            where = " FROM chunks WHERE hash=? AND (? IS NULL OR page=?)"
            args = (key, page, page)
            count, = db.execute("SELECT count(*)" + where, args).fetchone()
            rows = db.execute("SELECT ref" + where + " ORDER BY page,start LIMIT 8 OFFSET ?", (*args, offset))
            return dict(total=count, chunks=[library._quote(db, row[0]) for row in rows])

    @router.post("", status_code=201)
    def upload(file: UploadFile, metadata: str = Form()):
        try:
            meta = Metadata.model_validate_json(metadata)
        except ValueError as exc:
            raise HTTPException(422, "请检查文献名称、知识库和年份") from exc
        return catalog.change(upload=file, meta=meta)

    @router.put("/{key}")
    def replace(key: str, file: UploadFile):
        return catalog.change(old=key, upload=file)

    @router.patch("/{key}")
    def edit(key: str, meta: Metadata):
        with library._snapshot(catalog.path, mode="rw") as db:
            if not db.execute("UPDATE catalog SET metadata=? WHERE hash=?", (meta.model_dump_json(), key)).rowcount:
                raise HTTPException(404, "文献已变化，请刷新")
        return dict(id=key)

    @router.delete("/{key}")
    def remove(key: str):
        return catalog.change(old=key)

    app.include_router(router)
