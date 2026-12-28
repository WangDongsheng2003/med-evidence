"""Opt-in, authenticated text records. Only the browser keeps the case archive."""
import asyncio
import hmac
import json
import os
from pathlib import Path
import re
import secrets
from threading import Lock

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from . import dialogue, knowledge_scope, library
from .index import search_index, terms

KEY_LOCK = Lock()
MAX_RECORD = 4 * 1024 * 1024
TEXT = {"document", "note", "previous"}
SUBJECTS = ("甲状腺", "前列腺", "乳腺", "肺结节", "胸部", "脑部", "肝脏", "肾脏", "胸片", "MRI", "CT", "病理", "超声", "视野")
SCOPE_HINT = "当前文献范围内没有找到与该部位或检查类型匹配的依据，请核对知识库或补充相关文献。"


class Save(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    snapshot: str = Field(pattern="^[0-9a-f]{48}$")


class Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    payload: str = Field(min_length=1, max_length=MAX_RECORD)
    signature: str = Field(pattern="^[0-9a-f]{64}$")


def resume_inputs(body):
    return dict(team=body.team, automatic=body.automatic,
                sources=[s.model_dump(exclude_none=True) for s in body.sources if s.tool in TEXT],
                hadImages=bool(body.imaging or body.histology or body.previous_imaging or
                               any(s.tool not in TEXT for s in [*body.sources, *body.unavailable])),
                incomplete=bool(body.unavailable))


def public(data, ticket):
    return dict({k:v for k,v in data.items() if k != "_resume"}, snapshot=ticket)


class ReferenceScope(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    collection: str = Field(default="", max_length=64)
    source: str = Field(default="", pattern="^([a-f0-9]{64})?$")


def references(db, search, query, scope=None):
    """Search only the requested terms. Literature is never case evidence."""
    result = dict(query=query, items=[], unavailable=False)
    seen = set()
    retrieval = knowledge_scope.bilingual_query(query)
    wanted = {t for t in terms(retrieval) if len(t)>1}
    filtered = False
    if not wanted:
        return result
    try:
        with library._snapshot(db) as conn:
            rank = search or search_index
            if scope:
                from .catalog import restrict, scope_keys
                if not scope_keys(conn, **scope):
                    return dict(result, invalid_scope=True)
                rank = restrict(rank, **scope)
            depth = min(12, getattr(rank, "candidates", None) or 12)
            for hit in library._hits(conn, retrieval, depth, rank):
                quote = library._quote(conn, hit["evidence_id"])
                page = (quote["sha256"], quote["page"])
                if page in seen or not wanted.intersection(terms(quote["text"])):
                    continue
                title = re.sub(r"^\d+[_ -]+", "", Path(quote["sources"][0]).stem).replace("_"," ")
                if not knowledge_scope.accepts(conn,query,quote,preview=True):
                    filtered = True
                    continue
                seen.add(page)
                result["items"].append(dict(id=f"L{len(seen)}", title=title[:90], page=quote["page"],
                                            evidence_id=quote["evidence_id"], sha256=quote["sha256"],
                                            snippet=quote["text"][:240], stale=False))
                if len(seen)==3:
                    break
            if not result["items"] and (filtered or knowledge_scope.topics(query,knowledge_scope.SUBJECTS)
                                       or knowledge_scope.topics(query,knowledge_scope.MODALITIES)):
                result["scope_hint"] = SCOPE_HINT
    except Exception:
        # An unavailable index must not hide completed case work.
        result.update(items=[], unavailable=True)
    return result


def integrate_references(data, db, search, query, choose, checkpoint):
    """Use the local model to select a passage, never generate a quote."""
    scope = data.get("reference_scope")
    measured = next((r for r in data["evidence"] if r["tool"] in {"measure","box_measure"}), None)
    result = references(db, search, query, scope)
    checkpoint()
    topics = knowledge_scope.expand(query,[k for k in SUBJECTS if k in query.upper()])
    retry = " ".join(topics)
    if (not result["items"] and not result["unavailable"] and not result.get("invalid_scope")
            and retry and retry != query):
        result = references(db, search, retry, scope)
        result["initial_query"] = query
        data.setdefault("replans", []).append("文献未命中，在原范围内按「"+retry+"」补查一次。")
        checkpoint()
    data["literature"] = result
    candidates = {}
    for item in result["items"]:
        if not knowledge_scope.compatible(query,item["title"],item["snippet"]):
            continue
        for sentence in re.findall(r"[^。！？\n]+[。！？]", item["snippet"]):
            sentence = sentence.strip()
            if not 9 <= len(sentence) <= 190 or not set(terms(sentence)).intersection(terms(query)):
                continue
            if not knowledge_scope.compatible(query,item["title"],sentence):
                continue
            if measured and not re.search("测量|大小|径线|长径|直径|面积|尺寸|宽度|高度|横径|纵径",sentence):
                continue
            candidates[str(len(candidates)+1)] = (item,sentence)
    if not candidates:
        return
    context = {"检索词":query, "任务":data["plan"]["goal"],
               "工具核对主题":"影像尺寸的测量方法与限制" if measured else "本次检查方法和资料核对",
               "候选":{k:v[1] for k,v in candidates.items()}}
    try:
        selected = choose("只选择直接说明核对方法或局限的一句背景资料，不选诊断、治疗或处置建议。"
                          "不相关或无法确认时选 none。", context, ["none",*candidates])
    except (HTTPException, ValueError, TypeError, KeyError):
        return
    checkpoint()
    if selected in candidates:
        item, quote = candidates[selected]
        result["link"] = dict(id=item["id"], quote=quote, ref=measured["id"] if measured else "")


def background(result):
    link = result.get("link")
    if not link:
        return ""
    ref = next((r for r in result["items"] if r["id"]==link["id"]), None)
    if not ref or ref["stale"] or link["quote"] not in ref["snippet"]:
        return ""
    title = "测量方法核对 ["+link["ref"]+"]" if link["ref"] else "方法核对"
    return title+"　文献背景 ["+link["id"]+"]　"+link["quote"]


def recheck(db, data):
    allowed = None
    if data.get("reference_scope"):
        from .catalog import scope_keys
        try:
            with library._snapshot(db) as conn:
                allowed = set(scope_keys(conn, **data["reference_scope"]))
        except Exception:
            allowed = set()
    for ref in data.get("literature", {}).get("items", []):
        try:
            current = library.show(db, ref["evidence_id"])
            ref["stale"] = ((allowed is not None and current["sha256"] not in allowed)
                            or current["sha256"]!=ref["sha256"] or current["page"]!=ref["page"]
                            or current["text"][:240]!=ref["snippet"])
        except Exception:
            ref["stale"] = True


def _key(db, create):
    path = db.with_name(db.name+".case-key")
    with KEY_LOCK:
        if create and not path.exists():
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(secrets.token_bytes(32))
        key = path.read_bytes()
        if len(key)!=32:
            raise OSError("invalid local case key")
        return key


def _sign(db, payload, create=False):
    return hmac.digest(_key(db, create), payload.encode("utf-8"), "sha256").hex()


def mount(app, snapshots, db):
    private = [Depends(dialogue.require_workbench)]

    @app.post("/assistant/mdt/archive", dependencies=private)
    def archive(body: Save, response: Response):
        response.headers["Cache-Control"]="no-store"
        data = snapshots.get(body.snapshot)
        if not data:
            raise HTTPException(410,"临时记录已过期，请从任务历史恢复已保存的病例，或重新会诊。")
        # Never sign a caller-supplied report, raw image, preview or reusable session ID.
        clean = dict(data, figures={}, readings=[
            {k:v for k,v in reading.items() if k not in {"preview","images"}} for reading in data["readings"]])
        payload = json.dumps(dict(schema=1, report=clean), ensure_ascii=False, separators=(",",":"))
        if len(payload)>MAX_RECORD or re.search(r"sk-[a-z0-9_-]{12,}", payload, re.I):
            raise HTTPException(422,"记录过长或含疑似密钥，无法保存。")
        try:
            return dict(payload=payload, signature=_sign(db, payload, True))
        except OSError:
            raise HTTPException(503,"无法访问本机病例校验文件，请检查目录权限。") from None

    @app.post("/assistant/mdt/restore", dependencies=private)
    async def restore(body: Record, response: Response):
        response.headers["Cache-Control"]="no-store"
        try:
            signature = await asyncio.to_thread(_sign, db, body.payload)
        except OSError:
            raise HTTPException(409,"找不到原工作台的病例校验文件。请在原环境恢复或查看本地文字。") from None
        if not hmac.compare_digest(signature, body.signature):
            raise HTTPException(409,"病例校验未通过，无法继续会诊或导出。")
        saved = json.loads(body.payload)
        if saved["schema"]!=1:
            raise HTTPException(409,"病例版本不兼容。")
        data = saved["report"]
        await asyncio.to_thread(recheck, db, data)
        ticket = snapshots.save(data)
        asyncio.get_running_loop().call_later(snapshots.ttl, snapshots.discard, ticket)
        return dict(result=public(data, ticket), inputs=data["_resume"])
