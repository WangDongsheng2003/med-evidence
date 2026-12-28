"""Local deployment settings. No credentials or arbitrary command line fragments."""
from dataclasses import asdict, dataclass
from functools import lru_cache
import os
from pathlib import Path
import sqlite3
import tomllib

VISION_NAME = "med-evidence-vision"


@dataclass(frozen=True)
class Settings:
    port: int = 8024
    vision_port: int = 8036
    vision: str = "auto"
    database: str = "local/demo/index.sqlite3"
    documents: str = "local/demo/documents"
    generator: str = "local/generator/model.gguf"
    encoder: str = "local/encoder"
    reranker: str = "local/reranker"
    retrieval: str = "bm25"
    vision_program: str = "local/vision/runtime/llama-server.exe" if os.name=="nt" else "local/vision/runtime/llama-server"
    vision_model: str = "local/vision/Qwen3VL-2B-Instruct-Q4_K_M.gguf"
    projector: str = "local/vision/mmproj-Qwen3VL-2B-Instruct-F16.gguf"
    threads: int = 4
    startup_seconds: int = 120
    generation_seconds: int = 60
    generation_retries: int = 1
    model_calls: int = 32
    model_seconds: int = 90
    read_attempts: int = 12
    read_seconds: int = 5

    @classmethod
    def load(cls, path):
        try:
            with path.open("rb") as src:
                values = tomllib.load(src)
        except (tomllib.TOMLDecodeError,UnicodeDecodeError) as exc:
            raise ValueError("配置格式有误，请使用 UTF-8 TOML，Windows 路径请用单引号或正斜杠。") from exc
        defaults = asdict(cls())
        if values.keys()-defaults.keys():
            raise ValueError("存在未知配置项，请对照 deploy/workbench.example.toml。")
        for key,value in values.items():
            if type(value) is not type(defaults[key]) or (isinstance(value,str) and not value.strip()):
                raise ValueError(f"配置项 {key} 类型有误或为空。")
        settings = cls(**values)
        for key,minimum,maximum in (
            ("port",1024,65535),("vision_port",1024,65535),("threads",1,64),("startup_seconds",5,600),
            ("generation_seconds",1,600),("generation_retries",0,2),("model_calls",1,64),
            ("model_seconds",1,600),("read_attempts",1,20),("read_seconds",1,30)):
            if not minimum<=getattr(settings,key)<=maximum:
                raise ValueError(f"{key} 必须在 {minimum} 到 {maximum} 之间。")
        if settings.port==settings.vision_port:
            raise ValueError("工作台与视觉模型不能共用同一个端口。")
        if settings.vision not in ("auto","external","off"):
            raise ValueError("vision 仅支持 auto、external 或 off。")
        if settings.retrieval not in ("bm25","maintain","hybrid"):
            raise ValueError("retrieval 仅支持 bm25、maintain 或 hybrid。")
        return settings


@lru_cache(maxsize=1)
def current():
    # Only the launcher opts into this file. Ordinary CLI commands remain independent.
    path = os.environ.get("MED_EVIDENCE_CONFIG")
    return Settings.load(Path(path)) if path else Settings()


def gguf(path):
    try:
        with Path(path).open("rb") as stream:
            return stream.read(4)==b"GGUF"
    except OSError:
        return False


def inspect_index(path, documents=None):
    """Check real read access to the schema and FTS index, without creating a database."""
    from contextlib import closing
    try:
        uri = Path(path).resolve().as_uri()+"?mode=ro"
        with closing(sqlite3.connect(uri,uri=True,timeout=1)) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT root FROM med_evidence_v1").fetchone()
            if not row or not row[0]:
                return False,"缺少索引配置，请检查资料库。"
            if documents is not None and Path(row[0])!=Path(documents).resolve():
                return False,"资料目录与索引绑定的目录不一致，请核对 documents 和 database。"
            db.execute("SELECT id, text FROM chunks LIMIT 1").fetchone()
            db.execute("SELECT rowid FROM passages WHERE passages MATCH 'probe' LIMIT 1").fetchone()
            count = db.execute("SELECT count(*) FROM sources").fetchone()[0]
            return True,f"索引可读，共 {count} 份资料。"
    except (OSError,ValueError,sqlite3.Error):
        return False,"索引不可读，请检查文件、数据库格式或文件占用。"
