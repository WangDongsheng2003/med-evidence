"""Read-only follow-up on one confirmed review. Never index uploaded reports."""
from hashlib import sha256
import re
import sqlite3

from fastapi import HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import knowledge_scope, library, report_images, report_series
from .case_pdf import WRITER


class Checked(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    review: report_series.Review
    receipt: str = Field(pattern=r"^[a-f0-9]{64}$")


class Linked(Checked):
    links: list[report_images.ImageLink] = Field(default_factory=list, max_length=6)


class Export(Linked):
    previews: list[str] = Field(default_factory=list, max_length=6)


class Question(Linked):
    question: str = Field(min_length=1, max_length=200)


def receipt(review):
    """Bind the interactive result to both the source revision and the chosen tracks."""
    return sha256(review.model_dump_json().encode()).hexdigest()


def checked(body: Linked):
    if not body.review.confirmed or body.receipt != receipt(body.review):
        raise HTTPException(409, "请先核对当前资料和目标分组，重新生成摘要。")
    try:
        result = report_series.review(body.review)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if result["blocked"] or not result["summary"]:
        raise HTTPException(409, "资料仍有冲突，请重新核对。")
    if body.links:
        try:
            result["images"] = report_images.notes(result, body.links)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    return result


# Longest match prevents an isolated request for 低回声 from being answered
# using a definition of 极低回声. Send only canonical, present terms to search.
_TERMS = ("极低回声", "明显低回声", "低回声", "等回声", "高回声", "无回声", "混合回声",
          "实性为主", "囊性为主", "囊实性", "实囊性", "实性", "囊性", "海绵状",
          "纵横比", "垂直位", "水平位", "微钙化", "点状强回声", "甲状腺结节")
_TERM = re.compile("|".join(sorted(_TERMS, key=len, reverse=True)))


def _topics(data):
    topics = {}
    for item in data["items"]:
        for row in item["rows"]:
            # In “上极低回声”, 极 belongs to the location, not the echo description.
            quote = re.sub(r"[上中下]极", " ", row["quote"])
            terms = set(_TERM.findall(quote))
            if "甲状腺" in quote and "结节" in quote:
                terms.add("甲状腺结节")
            for term in terms:
                topics.setdefault(term, []).append(row["key"])
    return topics


def enrich(result, body):
    if result["summary"]:
        for item in result["items"]:
            if item["role"] in ("ultrasound","radiology"):
                item["image_lines"] = report_images.extracted_lines(item)
        result["receipt"] = receipt(body)
        topics = _topics(result)
        result["topics"] = [term for term in _TERMS if term in topics]
        rows = {r["key"]: r for item in result["items"] for r in item["rows"]}
        for track in result["tracks"]:
            points = [rows[key] for key in track["keys"]]
            track["points"] = [dict(ref=r["key"], date=r["date"], mm=r["maximum_mm"],
                                    site=r["site"]+r["level"], line=r["line"]) for r in points]
    return result


def _definition(db, search, term):
    # A keyword hit alone is not a definition. Keep only a complete, contiguous
    # definition from one source, including its final punctuation.
    pattern = re.compile(r"(?:\([^()]{1,65}\)|（[^（）]{1,65}）)?(?:[:：]|是指|指的是|指|定义为)"
                         r"[^；;。！？ꎮꎻ]{4,185}[；;。！？ꎮꎻ]")
    scope = "甲状腺 超声"
    with library._snapshot(db) as conn:
        seen = set()
        for query in (scope+" "+term+" 定义", term):
            for hit in search(conn, query, 20):
                if hit.key in seen:
                    continue
                seen.add(hit.key)
                quote = library._quote(conn, hit.key)
                if not knowledge_scope.accepts(conn, scope, quote):
                    continue
                flat = re.sub(r"\s+", "", quote["text"])
                for token in _TERM.finditer(flat):
                    if token[0] != term or not (end := pattern.match(flat, token.end())):
                        continue
                    excerpt = flat[token.start():end.end()].translate(str.maketrans("ꎬꎮꎻ","，。；"))
                    return dict(evidence_id=hit.key, page=quote["page"], sources=quote["sources"],
                                text=excerpt)
    return None


def _reply(kind, answer, refs=(), citation=None):
    return dict(kind=kind, answer=answer, refs=list(dict.fromkeys(refs)),
                citations=[citation] if citation else [])


def answer(data, question, db, search):
    q = re.sub(r"\s+", "", question)
    items = data["items"]
    if re.search("诊断|良恶|恶性|良性|癌|严重|风险|治疗|用药|开药|手术|要不要|需不需要|建议|危险|概率|分级|多久复查", q):
        return _reply("unavailable", "这里可以核对报告记录和术语出处。个人诊断、风险和处理方案请咨询医生。")
    if re.search("原图|原始影像|关联影像|图像复核|复测|标尺", q):
        if not data.get("images"):
            return _reply("unavailable", "本轮还没有确认关联的原图。")
        return _reply("records", "\n\n".join(data["images"])+"\n复测不参与报告趋势计算。",
                      [line[1:line.index("]")] for line in data["images"]])
    if re.search("待核|核对什么|还缺|缺失|不一致|冲突|复诊.{0,5}问", q):
        notes = [(c["message"],c["refs"]) for c in data["checks"] if c["status"]!="match"]
        for item in items:
            notes.extend((warning,[item["ref"]]) for warning in item["warnings"])
            for row in item["rows"]:
                notes.extend((warning,[row["key"]]) for warning in row["warnings"])
        if not notes:
            return _reply("records", "本轮没有额外的待核提示。请继续对照原件确认检查日期、目标和测量方向。")
        lines = [f"{'、'.join(refs)}　{text}" for text,refs in notes[:8]]
        if len(notes)>8:
            lines.append("其余待核项请查看完整摘要。")
        return _reply("records", "\n".join(lines), [r for _,refs in notes[:8] for r in refs])
    if re.search("哪些报告|哪次|哪份|哪几次|哪一期|哪一份|哪里提|哪里写", q):
        selected = set()
        for term in _TERM.findall(q):
            selected.update(_topics(data).get(term, ()))
        rows = [r for i in items for r in i["rows"] if r["key"] in selected]
        if rows:
            lines = [f'{row["key"]}　{row["date"] or "日期待核"}　{row["quote"]}' for row in rows[:8]]
            if len(rows)>8:
                lines.append("其余匹配项请查看完整摘要。")
            return _reply("records", "\n".join(lines), [row["key"] for row in rows[:8]])
        if _TERM.search(q):
            return _reply("unavailable", "已提取的报告记录中未匹配到该术语，请直接核对原文。")
    if re.search("病理|取材|标本|穿刺|送检|放射科|检验|化验|主诉|临床记录",q):
        terms = re.findall("病理|取材|标本|穿刺|送检|放射科|检验|化验|主诉|临床记录",q)
        notes = [(i,n) for i in items for n in i["notes"]
                 if any(t in report_series.LABELS[i["role"]]+n["label"]+n["value"] for t in terms)]
        if not notes:
            return _reply("unavailable","摘要未提取到对应记录，请查看原件或补充核对后的资料。")
        lines = [f'{n["ref"]}　{report_series.LABELS[i["role"]]}　{n["value"]}' for i,n in notes[:8]]
        return _reply("records","相关记录摘录，未推断目标对应关系。\n"+"\n".join(lines),
                      [n["ref"] for _,n in notes[:8]])
    if re.search("变化|差值|相差|差多少|最大径|大小|尺寸|多大|长大|大了多少|趋势|对比", q):
        tracks = data["tracks"]
        if not tracks:
            return _reply("unavailable", "没有经人工确认的可比记录。请先核对两期以上的目标和测量方向。")
        lines, refs = [], []
        for n, track in enumerate(tracks,1):
            if (group := re.search(r"第(\d{1,3})组",q)) and int(group[1])!=n:
                continue
            a, b = track["points"][0], track["points"][-1]
            lines.append(f"第 {n} 组　{a['site']}　{a['date']} {a['mm']} mm → {b['date']} {b['mm']} mm，"
                         f"末次减首次 {track['total']:+g} mm。末次较前一次 {track['deltas'][-1]:+g} mm。")
            refs.extend([a["ref"], track["keys"][-2], b["ref"]])
        if not lines:
            return _reply("unavailable","未找到该组已确认的对比记录。")
        return _reply("records", "\n".join(lines+["仅对比已配对的报告读数，不能据此判断病情。"]), refs)
    if re.search("时间线|检查时间|检查日期|哪天|何时|什么时候|做过哪些检查", q):
        return _reply("records", "\n".join(f'{i["ref"]}　{report_series.LABELS[i["role"]]}　'
                                          f'{i["kind"]} {i["date"] or "日期待核"}' for i in items),
                      [i["ref"] for i in items])
    hits = list(dict.fromkeys(_TERM.findall(q)))
    topics = _topics(data)
    if len(hits)>1:
        return _reply("unavailable", "请每次查询一个术语，便于逐条核对出处。")
    if not hits or hits[0] not in topics:
        return _reply("unavailable", "没有匹配到可解释的报告术语。可询问尺寸变化、检查时间或待核事项。")
    term = hits[0]
    try:
        citation = _definition(db, search, term)
    except (ValueError, OSError, sqlite3.Error, RuntimeError):
        return _reply("unavailable", "本机文献检索暂不可用，请检查知识库。", topics[term])
    if not citation:
        return _reply("unavailable", "报告提及「"+term+"」，当前知识库未找到可核对的完整定义。", topics[term])
    return _reply("literature", "报告提及「"+term+"」。以下为本机文献中的定义，仅供理解术语。",
                  topics[term], citation)


def mount(app, db, search):
    @app.post("/reports/series/images", summary="复核影像与检查的人工关联，重算两点距离")
    def images(body: Linked):
        return JSONResponse({"notes":checked(body).get("images",[])}, headers={"Cache-Control":"no-store"})

    @app.post("/reports/series/ask", summary="核对本轮报告记录或回读本地术语释义")
    def ask(body: Question):
        result = enrich(checked(body), body.review)
        return JSONResponse(answer(result,body.question,db,search), headers={"Cache-Control":"no-store"})

    @app.post("/reports/series/pdf", summary="从已核对的分组与原文重建复诊资料 PDF")
    def export(body: Export):
        result = enrich(checked(body),body.review)
        if body.previews and len(body.previews) != len(body.links):
            raise HTTPException(422, "请核对影像预览与检查的对应关系。")
        if not WRITER.acquire(False):
            raise HTTPException(429, "正在生成其他报告，请稍后重试。")
        try:
            from .report_series_pdf import render
            if body.previews:
                from PIL import Image
                try:
                    result["previews"] = [report_images.thumbnail(value, link)
                                          for value,link in zip(body.previews,body.links)]
                except (Image.DecompressionBombError, SyntaxError):
                    raise ValueError("invalid preview") from None
            content = render(result)
        except ImportError:
            raise HTTPException(503, "请检查本机 PDF 导出依赖。") from None
        except (ValueError, OSError):
            raise HTTPException(422, "无法排版，请检查原文及影像预览后重试。") from None
        finally:
            WRITER.release()
        return Response(content,media_type="application/pdf",headers={
            "Cache-Control":"no-store","Content-Disposition":"attachment; filename=visit-summary.pdf"})
