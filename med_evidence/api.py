"""Loopback HTTP interface for one local index and a single inference worker."""
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
import sqlite3
from threading import Lock
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import agent, assistant, library, measurement, qa, report_series, report_tools, sessions, segmentation, vision
from .index import search_index
from .timed_chat import TimedChat
from .ultrasound_plan import plan_tools
from .image_draft import DraftInput, compose

SessionName = Annotated[str, Field(pattern=r"^[\w-]{1,64}$")]
Page = Annotated[int, Field(ge=1)]


class ImageInstruction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    instruction: str = Field(min_length=1, max_length=200)


class ReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current: str = Field(min_length=1, max_length=report_tools.MAX_TEXT)
    previous: str = Field(default="", max_length=report_tools.MAX_TEXT)
    tool: Literal["extract_nodules", "check_report", "compare_reports", "auto"]
    instruction: str = Field(default="", max_length=200)
    pairs: list[tuple[Annotated[int, Field(strict=True)], Annotated[int, Field(strict=True)]]] = Field(
        default_factory=list, max_length=60)

    @model_validator(mode="after")
    def nonblank(self):
        if not self.current.strip():
            raise ValueError("请填写本次报告")
        if not self.previous.strip():
            self.previous = ""
        self.instruction = self.instruction.strip()
        return self


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=400, examples=["像素间距缺失时保留什么？"])
    k: int = Field(default=3, ge=1, le=20)


class FilteredSearch(SearchRequest):
    collection: str = Field(default="", max_length=64)
    source: str = Field(default="", pattern="^([a-f0-9]{64})?$")


class AskRequest(SearchRequest):
    policy: Literal["strict", "relaxed", "aliases"] = "strict"
    context_chars: int = Field(default=1600, ge=1, le=4096)


class SingleAskRequest(AskRequest):
    focus: bool = False
    decompose: bool = False
    verify_parts: bool = False


class AgentRequest(AskRequest):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"question": "像素间距缺失时保留什么？", "session": "demo", "k": 3}
    ]})
    plan: bool = False
    max_steps: int = Field(default=5, ge=1, le=22)
    read_batch: int = Field(default=3, ge=1, le=20)
    allow_pages: list[Page] | None = Field(default=None, max_length=500)
    session: SessionName | None = None
    from_turn: int | None = Field(default=None, ge=1)
    standalone: bool = False

    @model_validator(mode="after")
    def check_session(self):
        if (self.from_turn is not None or self.standalone) and not self.session:
            raise ValueError("追问参数需要会话名")
        if self.from_turn is not None and self.standalone:
            raise ValueError("不能同时追问和开启新话题")
        return self


def _result(data):
    # Keep measurements and traces intact even when inference failed.
    if data.get("status") == "failed":
        code = 504 if data["reason"] == "model_timeout" else 503
        return JSONResponse(data, status_code=code)
    return data


def mount_report_import(app, decoding):
    @app.post("/reports/scan", summary="本机识别扫描件，返回待确认的文字")
    def scan_report(file: UploadFile):
        from .report_scan import scan
        raw = file.file.read(6 * 1024 * 1024 + 1)
        if len(raw)>6 * 1024 * 1024:
            raise HTTPException(413,"扫描件上限为 6 MiB。")
        if not decoding.acquire(blocking=False):
            raise HTTPException(429,"正在处理其他资料，请稍后再试。")
        try:
            return JSONResponse(scan(raw),headers={"Cache-Control":"no-store"})
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
        finally:
            decoding.release()

    @app.post("/reports/import", summary="读取脱敏报告文本，不写入知识库")
    def import_report(file: UploadFile):
        raw = file.file.read(6 * 1024 * 1024 + 1)
        if len(raw) > 6 * 1024 * 1024:
            raise HTTPException(413, "单份报告不能超过 6 MiB。")
        try:
            with decoding:
                text = report_tools.read_document(raw)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return JSONResponse(dict(text=text), headers={"Cache-Control": "no-store"})


def create_app(db: Path, llm: Path, *, search=search_index, timeout=60, retries=1, catalog=None, report=None,
               require_model=False):
    worker = TimedChat(llm, timeout)
    generation = Lock()
    decoding = Lock()

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            worker.close()

    app = FastAPI(title="MedEvidence", version="0.1.0", lifespan=lifespan, redoc_url=None,
                  description="本地合成示例。先试检索，再按 evidence_id 回读原文。")
    from . import studies
    mask_ready = segmentation.mount(app, Path("local/segmentation"))
    study_sessions = studies.mount(app, db, llm, mask_ready)
    vision.mount(app, db, search, catalog is not None)
    assistant.mount(app)

    @contextmanager
    def model_slot():
        # TimedChat owns one pipe. Never interleave messages from different requests.
        if not generation.acquire(blocking=False):
            raise HTTPException(429, "本地模型正在处理其他请求", headers={"Retry-After": "1"})
        try:
            yield
        finally:
            generation.release()

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        # Do not echo uploaded bytes, prompts or local paths in errors.
        fields = [{"loc": e["loc"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse({"detail": fields}, status_code=422)

    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    async def storage_error(request, exc):
        return JSONResponse({"detail": "本地存储暂不可用，请检查索引和文件权限"}, status_code=503)

    @app.exception_handler(ValueError)
    async def invalid_state(request, exc):
        return JSONResponse({"detail": "索引或模型配置不可用，请检查同步状态和检索参数"}, status_code=503)

    @app.exception_handler(sessions.SessionConflict)
    async def conflict(request, exc):
        return JSONResponse({"detail": "会话或索引已变化，请刷新后重试"}, status_code=409)

    mount_report_import(app,decoding)
    from . import report_followup
    report_followup.mount(app, db, search)

    @app.post("/reports/series", summary="整理多期原文，核对同一目标并生成可追溯摘要")
    def report_history(body: report_series.Review):
        try:
            data = report_followup.enrich(report_series.review(body), body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @app.post("/ultrasound/plan", summary="仅根据任务文字规划本机影像工具")
    def plan_image(body: ImageInstruction):
        try:
            with model_slot():
                plan = plan_tools(body.instruction, worker.complete)
        except (TimeoutError, ConnectionError, qa.GenerationError, qa.ModelUnavailable) as exc:
            raise HTTPException(503, "本地模型暂不可用，可手动选工具。") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return JSONResponse(plan, headers={"Cache-Control": "no-store"})

    @app.post("/ultrasound/draft", summary="按已测数值生成本机影像观察草稿")
    def draft_image(body: DraftInput):
        try:
            with model_slot():
                result = compose(body, worker.complete)
        except (TimeoutError, ConnectionError, qa.GenerationError, qa.ModelUnavailable) as exc:
            raise HTTPException(503, "本地模型未生成有效草稿。") from exc
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/reports/run", summary="提取结节、核对报告字段或对比已确认的记录")
    def run_report(body: ReportInput):
        tool = body.tool
        try:
            if tool == "auto":
                if not body.instruction or body.pairs:
                    raise ValueError("请填写任务，配对需在对比页手动确认。")
                with model_slot():
                    tool = report_tools.select_tool(body.instruction, worker.complete)
            data = report_tools.run(body.current, body.previous, tool, body.pairs)
        except (TimeoutError, ConnectionError, qa.GenerationError, qa.ModelUnavailable) as exc:
            raise HTTPException(503, "本地模型暂不可用，请手动选择工具。") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return JSONResponse(dict(data, selected_by="model" if body.tool == "auto" else "user"),
                            headers={"Cache-Control": "no-store"})

    @app.get("/health", summary="检查服务和本地文件状态")
    def health():
        status = dict(status="ok", index_present=db.is_file(), model_present=llm.is_file())
        if catalog is not None:
            status.update(managed=True, intent_routing=True)
            if report is not None:
                status["benchmark"] = True
        return status

    @app.get("/health/ready",summary="检查工作台就绪状态和本机模型")
    def readiness(models: bool = False):
        from importlib.util import find_spec
        from . import runtime_config
        readable, detail = runtime_config.inspect_index(db)
        generator = runtime_config.gguf(llm) and find_spec("llama_cpp") is not None
        usable = readable and (generator or not require_model)
        result = dict(service="med-evidence",ready=usable,managed=catalog is not None,
                      index=readable,index_note=detail,generator=generator,require_model=require_model)
        if models:
            try:
                vision.check()
                result.update(vision=True,vision_note="接口、模型标识和视觉能力检查通过。")
            except vision.Unavailable as exc:
                result.update(vision=False,vision_note=str(exc))
        return JSONResponse(result,status_code=200 if usable else 503,headers={"Cache-Control":"no-store"})

    @app.post("/search", summary="检索手册片段")
    def find(body: FilteredSearch):
        if (body.collection or body.source) and catalog is None:
            raise HTTPException(422, "此服务未启用文献管理")
        from .catalog import restrict
        return library.query(db, body.question, body.k, search=restrict(search, body.collection, body.source))

    @app.get("/evidence/{evidence_id}", summary="按证据编号回读原文")
    def evidence(evidence_id: str):
        try:
            return library.show(db, evidence_id)
        except library.EvidenceNotFound as exc:
            raise HTTPException(404, "引用不存在或已过期") from exc

    @app.post("/ask", summary="根据原文回答一个问题")
    def ask(body: SingleAskRequest):
        with model_slot():
            try:
                return qa.ask(db, generate=worker, search=search, **body.model_dump())
            except TimeoutError as exc:
                raise HTTPException(504, "模型推理超时") from exc
            except qa.OutputLimit as exc:
                raise HTTPException(503, str(exc)) from exc
            except (qa.ModelUnavailable, qa.GenerationError, ConnectionError) as exc:
                raise HTTPException(503, "请检查本地模型和运行环境") from exc

    @app.post("/agent", summary="查看工具调用轨迹，可选多轮会话")
    def run_agent(body: AgentRequest):
        options = body.model_dump(exclude={"question", "session", "from_turn", "standalone"})
        options.update(search=search, retries=retries)
        with model_slot():
            if body.session is None:
                result = agent.run(db, body.question, worker.complete, **options)
            else:
                result = sessions.chat(db, body.session, body.question, worker.complete,
                                       from_turn=body.from_turn, standalone=body.standalone, **options)
        return _result(result)

    @app.get("/sessions/{session}/history", summary="查看本地会话记录")
    def history(session: SessionName, limit: Annotated[int, Query(ge=1, le=sessions.KEEP_TURNS)] = sessions.KEEP_TURNS,
                answers: bool = False):
        return sessions.history(db, session, limit, answers=answers)

    @app.post("/measure", summary="上传二值 PNG 掩膜，统计前景像素并可选查询手册")
    def measure(mask: Annotated[UploadFile, File(description="灰度 PNG，仅含 0 和 255")],
                height: Annotated[int, Form(gt=0)], width: Annotated[int, Form(gt=0)],
                row_mm: Annotated[float | None, Form(gt=0, allow_inf_nan=False)] = None,
                col_mm: Annotated[float | None, Form(gt=0, allow_inf_nan=False)] = None,
                explain: Annotated[bool, Form()] = False):
        if (row_mm is None) != (col_mm is None):
            raise HTTPException(422, "行列间距须一起提供或一起省略")
        data = mask.file.read(measurement.MAX_MASK_BYTES + 1)
        if len(data) > measurement.MAX_MASK_BYTES:
            raise HTTPException(413, "掩膜不能超过 16 MiB")
        spacing = None if row_mm is None else [row_mm, col_mm]
        try:
            with decoding:
                facts = measurement.measure(data, [height, width], spacing)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not explain:
            return dict(measurement=facts)
        try:
            with model_slot():
                result = measurement.explain(db, facts, worker.complete, search=search, retries=retries)
        except HTTPException as exc:
            if exc.status_code != 429:
                raise
            return JSONResponse(dict(status="failed", reason="model_busy", measurement=facts,
                                     answer=exc.detail, citations=[]), status_code=429, headers=exc.headers)
        except (ValueError, sqlite3.Error, OSError):
            result = dict(status="failed", reason="index_unavailable", measurement=facts,
                          answer="无法回读手册，请检查本地索引。", citations=[])
        return _result(result)

    if catalog is not None:
        from .catalog import mount
        from .streaming import mount_qa
        from . import collaboration, dialogue, mdt
        mdt.mount(app, study_sessions, db=db, search=search)
        dialogue.mount(app)
        collaboration.mount(app, db)
        mount(app, catalog)
        mount_qa(app, db, worker, model_slot, search, retries)
        if report is not None:
            from .evaluation import load_report

            @app.get("/qa/benchmark")
            def benchmark():
                try:
                    paths = report if isinstance(report, list) else [report]
                    data = load_report(db, paths[0])
                    if len(paths) > 1:
                        data["alternatives"] = [load_report(db, path) for path in paths[1:]]
                except (ValueError, KeyError, TypeError, OSError) as exc:
                    raise HTTPException(409, "评测报告失效或文献已变更，请用当前索引重新评测。") from exc
                return JSONResponse(data, headers={"Cache-Control": "no-store"})

    # Register last so the optional workbench never masks API routes.
    web = Path(__file__).with_name("_web")
    if (web / "index.html").is_file():
        app.mount("/", StaticFiles(directory=web, html=True), name="workbench")
    return app
