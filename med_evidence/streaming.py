"""Scoped workbench QA. Verify cloud selections before releasing each excerpt."""
import asyncio
import json
import re
from time import perf_counter
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from . import agent, deepseek, library, multisearch, qa, sessions, support
from .api import FilteredSearch, SessionName
from .catalog import restrict


class Scope(FilteredSearch):
    provider: Literal["local", "deepseek"] = "local"
    session: SessionName | None = None
    confirmation: str = Field(default="", max_length=64)


def _identity(db, body):
    if body.provider == "local" and not (body.collection or body.source):
        return body.session
    with library._snapshot(db) as conn:
        members = [r[0] for r in conn.execute(
            """SELECT hash FROM catalog WHERE (?='' OR hash=?)
               AND (?='' OR json_extract(metadata, '$.collection')=?) ORDER BY hash""",
            (body.source, body.source, body.collection, body.collection))]
    return deepseek.digest([body.session, body.provider, body.collection, body.source, members])


def _prepare(db, body, search):
    if re.search(r"sk-[A-Za-z0-9_-]{12,}", body.question) or re.match(
            r"sk-[A-Za-z0-9_-]{12,}", body.session or ""):
        raise HTTPException(422, "请勿在问题中填写密钥。")
    identity = _identity(db, body)
    state = sessions.prepare(db, identity, body.question, k=body.k) if body.session else {}
    if "status" in state:
        return {}, dict(state, session=body.session), None
    question = state.get("effective", body.question)
    single = body.provider == "local" and not body.session
    parts = multisearch.split(question, body.k) if single else []
    with library._snapshot(db) as conn:
        evidence, retrieved = qa._context(conn, question, multisearch.routed(search, parts), body.k, 1600)
        plan = qa.prepare_parts(conn, search, parts, evidence, body.k, 1600) if single else None
        if body.provider == "deepseek" and evidence:
            evidence = deepseek.candidates(conn, evidence, question)
            if not evidence:
                return state, qa._abstain("weak_overlap"), None
    if _identity(db, body) != identity:
        raise sessions.SessionConflict()
    if single:
        check = qa.single(question, evidence, retrieved, None, parts, plan=plan)
        if check["status"] != "preview":
            return state, check, None
        return state, None, (evidence, retrieved, parts, plan)
    if not evidence:
        return state, qa._abstain("context_too_small" if retrieved else "no_hits"), None
    if not any(qa.supported_intent(question, e["text"]) for e in evidence):
        return state, qa._abstain("unsupported_intent"), None
    if reason := support.reason(question, evidence):
        return state, qa._abstain(reason), None
    data = deepseek.payload(question, evidence)
    binding = deepseek.digest([data, identity, state.get("previous"), state.get("version"),
                               [(e["evidence_id"], e.get("span")) for e in evidence]])
    return state, None, (data, evidence, binding)


def _event(kind, **data):
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def mount_qa(app, db, worker, model_slot, search, retries):
    @app.get("/qa/history")
    def history(session: SessionName, provider: Literal["local", "deepseek"],
                source: str = "", collection: str = ""):
        body = Scope(question="history", session=session, provider=provider,
                     source=source, collection=collection)
        return dict(sessions.history(db, _identity(db, body), answers=True), session=session)

    @app.post("/qa/preview")
    def preview(body: Scope):
        if body.provider != "deepseek":
            raise HTTPException(422, "仅云端问答需要预览。")
        scoped = restrict(search, body.collection, body.source)
        _, _, prepared = _prepare(db, body, scoped)
        if not prepared:
            return {"offline": True}
        data, _, binding = prepared
        return dict(data=data, confirmation=binding, model=deepseek.MODEL)

    def local(body, question, scoped, usage, prepared):
        def complete(messages, schema=None):
            value = worker.complete(messages, qa.selection_schema(messages) if schema is None else schema)
            for field, count in (qa.token_counts(worker.last_usage) or {}).items():
                usage[field] = usage.get(field, 0) + count
            return value

        with model_slot():
            if body.session:
                return agent.run(db, question, complete, search=scoped, plan=True,
                                 k=body.k, retries=retries)
            evidence, retrieved, parts, plan = prepared
            return qa.single(question, evidence, retrieved, complete, parts, focus=True, plan=plan)

    @app.post("/qa/stream")
    async def answer(body: Scope, request: Request):
        scoped = restrict(search, body.collection, body.source)

        async def events():
            start = perf_counter()
            usage = {}
            try:
                yield _event("status", text="正在本机检索原文")
                state, result, prepared = await asyncio.to_thread(_prepare, db, body, scoped)
                if prepared and body.provider == "deepseek":
                    data, evidence, binding = prepared
                    if binding != body.confirmation:
                        raise deepseek.CloudError("问题、会话或资料有变化，请重新预览。")
                    key = request.headers.get("x-deepseek-key", "")
                    if not re.fullmatch(r"[a-zA-Z0-9_-]{16,160}", key):
                        raise deepseek.CloudError("请检查 DeepSeek 密钥格式。")
                    if await request.is_disconnected():
                        return
                    yield _event("status", text="等待 DeepSeek 选句，逐条核对原文")
                    seen, selected, refused = {}, [], False
                    released = 0
                    async with asyncio.timeout(90):
                        async for line in deepseek.stream(key, data, usage):
                            items = deepseek.selection(line, evidence, seen)
                            if not items and not selected and not refused:
                                refused = True
                                continue
                            if refused or not items:
                                raise deepseek.CloudError("回答格式不一致，本轮未保存。")
                            for source in items:
                                item = source.copy()
                                seen[item["id"]] = item.pop("span")
                                selected.append(item)
                            # Hold partial selections until the selected set covers the question.
                            if not state.get("parent") and not support.reason(data["question"], selected):
                                for verified in selected[released:]:
                                    yield _event("delta", text=qa._render([verified])["answer"])
                                released = len(selected)
                    if not selected and not refused:
                        raise deepseek.CloudError("云端未返回内容，本轮未保存。")
                    result = qa._render(selected) if selected else qa._abstain("insufficient_evidence")
                    result = qa.review(data["question"], result)
                    if result["status"] != "answered":
                        seen.clear()
                    result.update(policy="strict", extracts=seen, trace=[
                        dict(tool="search"), dict(tool="answer", accepted=list(seen))])
                elif prepared:
                    yield _event("status", text="本地模型正在核对引用")
                    result = await asyncio.to_thread(local, body, state.get("effective", body.question),
                                                     scoped, usage, prepared)
                if await request.is_disconnected():
                    return
                if state:
                    if await asyncio.to_thread(_identity, db, body) != state["session"]:
                        raise sessions.SessionConflict()
                    result = await asyncio.to_thread(sessions.finish, result, **state)
                    result["session"] = body.session
                result.pop("extracts", None)
                result["stats"] = dict(ms=round(1000 * (perf_counter() - start), 2),
                                       provider=body.provider if prepared else "offline",
                                       usage=usage or None)
                yield _event("done", **result)
            except (deepseek.CloudError, qa.OutputLimit) as exc:
                yield _event("error", text=str(exc))
            except sessions.SessionConflict:
                yield _event("error", text="会话或索引已变化，请重新载入。")
            except TimeoutError:
                yield _event("error", text="回答超时，请稍后再试。")
            except HTTPException as exc:
                yield _event("error", text=exc.detail)
            except Exception:
                yield _event("error", text="问答中断，请检查本地模型和索引。")

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
