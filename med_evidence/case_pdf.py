"""Build a local PDF from a completed, QC-checked case, never client-supplied prose."""
import base64
import hashlib
from io import BytesIO
from copy import deepcopy
import re
from threading import Lock

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from . import casebook, dialogue, case_archive

WRITER = Lock()
INK, TEAL, MUTED = "#15314A", "#00766D", "#496579"
FONT = "MedEvidenceCJK"


class Export(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    snapshot: str = Field(pattern="^[0-9a-f]{48}$")
    verified: bool
    images: bool = False
    figures: dict[str,str] = Field(default_factory=dict,max_length=12)


def approved_images(data, body):
    """Match local previews to the hashes and evidence numbers recorded at consultation."""
    if not body.images:
        if body.figures:
            raise ValueError("unexpected preview")
        return []
    if body.figures.keys()!=data["figures"].keys() or sum(map(len,body.figures.values()))>24*1024**2:
        raise ValueError("preview list mismatch")
    images = []
    for ref, encoded in body.figures.items():
        raw = base64.b64decode(encoded,validate=True)
        if hashlib.sha256(raw).hexdigest()!=data["figures"][ref]:
            raise ValueError("preview mismatch")
        images.append((ref,"本机预览",raw))
    for r in data["readings"]:
        if r.get("preview"):
            images.append((r["ref"],"既往检查" if r.get("prior") else "本次检查",
                           base64.b64decode(r["preview"],validate=True)))
        for label, image in zip(r["items"],r.get("images",[])):
            images.append((r["ref"],label,base64.b64decode(image,validate=True)))
    return images


def register_font():
    import pymupdf
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if FONT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT,BytesIO(pymupdf.Font("china-s").buffer)))


def render(data, names, images):
    from PIL import Image
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfgen.canvas import Canvas

    register_font()
    book, plan = data["case"], data["plan"]
    stream=BytesIO()
    pdf=Canvas(stream,pagesize=A4,pageCompression=1)
    pdf.setTitle("多科会诊研究报告 · "+book["number"])
    pdf.setAuthor("MedEvidence")
    w,h=A4
    left,right=40,w-40
    width=right-left
    y=0
    serial=0

    def text(x,top,s,size=10,color=INK,align=False,bold=False):
        pdf.setFillColor(HexColor(color))
        pdf.setFont("Helvetica-Bold" if bold else FONT,size)
        (pdf.drawRightString if align else pdf.drawString)(x,top,s)

    def line(top):
        pdf.setStrokeColor(HexColor("#CBDCDE"))
        pdf.setLineWidth(.6)
        pdf.line(left,top,right,top)

    def rect(x,top,span,height,color):
        pdf.setFillColor(HexColor(color))
        pdf.rect(x,top-height,span,height,stroke=0,fill=1)

    def page():
        nonlocal y
        if y:
            pdf.showPage()
        if pdf.getPageNumber()>120:
            raise ValueError("report too long")
        text(left,h-40,"MedEvidence",14,TEAL,bold=True)
        text(right,h-40,book["number"]+"    /    第 "+str(book["revision"])+" 版",10,MUTED,True)
        line(h-52)
        line(43)
        text(left,26,"仅供研究与人工复核，不能用于临床诊断。",9,MUTED)
        text(right,26,"第 "+str(pdf.getPageNumber())+" 页",9,MUTED,True)
        y=h-76

    def reserve(amount):
        if y-amount<48:
            page()

    def wrap(value,limit,size):
        for row in str(value).replace("µ","μ").replace("\u3000","  ").splitlines():
            linebuf=""
            used=0
            for word in re.findall(r"\[E\d+(?:\.\d+)?\]|[A-Za-z0-9_.+\-/]+|.",row.strip()):
                parts=[word] if pdfmetrics.stringWidth(word,FONT,size)<=limit else word
                for part in parts:
                    span=pdfmetrics.stringWidth(part,FONT,size)
                    if used+span>limit:
                        yield linebuf
                        linebuf=""
                        used=0
                    linebuf+=part
                    used+=span
            if linebuf:
                yield linebuf

    def paragraph(value,indent=0,size=10,color=INK):
        nonlocal y
        lines=list(wrap(value,width-indent,size))
        if len(lines)>1 and (len(lines[-1].strip())<12 or lines[-1].lstrip().startswith(("。","，","、","）","；"))):
            # Leave a little more context on the last line, especially before a source ID.
            lines=list(wrap(value,width-indent-55,size))
        for index,row in enumerate(lines):
            if index==len(lines)-2:
                reserve(2*(size+6))
            reserve(size+6)
            text(left+indent,y,row,size,color)
            y-=size+6
        y-=4

    def heading(title,extra=30):
        nonlocal serial,y
        reserve(37+extra)
        serial+=1
        y-=9
        text(left,y,f"{serial:02}",12,TEAL,bold=True)
        text(left+26,y,title,13)
        y-=10
        line(y)
        y-=18

    shown=set()
    def group(title,rows):
        rows=[r for r in (rows or []) if casebook.cited(r) not in shown]
        if rows:
            heading(title)
            for row in rows:
                claim=casebook.cited(row)
                if claim not in shown:
                    paragraph(claim)
                    shown.add(claim)

    def targets(index):
        nonlocal y
        if not index.get("rows"):
            return
        columns=[70,76,69,102,111,width-428]
        def cells(values,header=False):
            nonlocal y
            lines=[list(wrap(s,span-12,9)) for s,span in zip(values,columns)]
            height=10+13*max(map(len,lines))
            if not header and y-height<53:
                page()
                text(left,y,"报告目标对照 · 续",11,TEAL)
                y-=14
                cells(titles,True)
            rect(left,y,width,height,"#E3F2F0" if header else "#F5F8FA")
            x=left
            for block,span in zip(lines,columns):
                for j,value in enumerate(block):
                    text(x+6,y-15-13*j,value,9,TEAL if header else INK)
                x+=span
            y-=height+1
        titles=["科室","检查日期","目标号","部位","报告尺寸 / mm","依据"]
        heading("报告目标对照",90)
        cells(titles,True)
        for r in sorted(index["rows"],key=lambda r:(r["role"],r["target"],r["day"])):
            site="".join([r["organ"],r["side"],r["level"]])
            cells([names[r["role"]]+(" · 既往" if r["prior"] else ""),r["day"] or "待核",
                   r["target"] or "未编号",site or "待核","见限定原句" if r["uncertain"] else " × ".join(r["mm"]),
                   " ".join("["+ref+"]" for ref in r["refs"])])
        y-=12
        paragraph("尺寸来自报告原文。影像像素与报告毫米分列，区域归属须人工核对。",size=9,color=MUTED)
        for item in index.get("changes",[]):
            claim=casebook.cited(item)
            if claim not in shown:
                paragraph(claim)
                shown.add(claim)
        if index["clipped"]:
            paragraph("仅列出部分记录，请分批核对完整原件。",color=TEAL)

    def gallery():
        nonlocal y
        if not images:
            return
        manifest={m["id"]:names[m["role"]]+" · "+m["label"] for m in book["manifest"]}
        for i in range(0,len(images),2):
            pair=images[i:i+2]
            wide=len(pair)==1
            cell=width if wide else (width-14)/2
            photo=186 if wide else 132
            blocks=[]
            for ref,caption,raw in pair:
                title="["+ref+"] "+manifest[ref.split(".")[0]]
                hints=[r["text"] for r in data["assessment"].get("bindings",[]) if r["refs"][0]==ref]
                label=list(wrap(title,cell-16,9))
                lines=list(wrap("\n".join([caption,*hints]),cell-16,9))
                blocks.append((label,lines,raw))
            height=photo+27+13*max(len(a)+len(b) for a,b,_ in blocks)
            if i==0:
                heading("影像对照 · 预览图不可用于量距",height+4)
            elif y-height<52:
                page()
                text(left,y,"影像对照 · 续",11,TEAL)
                y-=15
            for col,(label,lines,raw) in enumerate(blocks):
                x=left+col*(cell+14)
                rect(x,y,cell,height,"#F2F7F7")
                rect(x+6,y-6,cell-12,photo,"#102738")
                with Image.open(BytesIO(raw)) as image:
                    if image.format!="PNG" or max(image.size)>2048 or image.width*image.height>2048**2:
                        raise ValueError("invalid image")
                    pdf.drawImage(ImageReader(image.convert("RGB")),x+6,y-photo-6,cell-12,photo,
                                  preserveAspectRatio=True,anchor="c")
                for j,s in enumerate(label+lines):
                    text(x+8,y-photo-21-j*13,s,9,TEAL if j<len(label) else INK)
            y-=height+12

    page()
    rect(left,y+11,4,26,TEAL)
    text(left+14,y-9,"多科会诊研究报告",20)
    text(right,y-6,book["created"].replace("T"," "),9,MUTED,True)
    y-=36
    paragraph(book["question"],size=11)
    paragraph(data["summary"],color=TEAL)
    if book.get("supplement"):
        paragraph(book["supplement"]["message"],color=MUTED)
    paragraph("参加科室    "+"  /  ".join(names[r["role"]] for r in data["roles"]),color=MUTED)
    if scope := data["assessment"].get("coverage"):
        paragraph("资料范围    "+"    ".join(casebook.cited(row) for row in scope),size=9)
    for item in data["assessment"].get("limits",[]):
        paragraph(casebook.cited(item),color=TEAL)
        shown.add(casebook.cited(item))
    answers=data["assessment"].get("answer",{}).get("lines",[])
    group("本次回答",answers)
    targets(data["assessment"].get("targets",{}))
    group("两期记录对照 · 影像未配准",[row for row in data["trends"] if row not in answers])
    group("关联变化",book.get("link_changes"))
    pairs=data["assessment"].get("fusion",[])
    if pairs:
        heading("多模态证据核验")
        reminders={}
        for pair in pairs:
            title=" ↔ ".join(names[k] for k in pair["roles"])
            paragraph(casebook.cited(dict(text=title+" · "+pair["label"]+"　"+pair["reason"],refs=pair["refs"])))
            reminders.setdefault(pair["action"],[]).append(title)
            for limit in pair["limits"]:
                reminders.setdefault(limit+"。",[]).append(title)
        for reminder,affected in reminders.items():
            if reminder:
                scope="、".join(affected)+" · " if len(affected)!=len(pairs) else ""
                paragraph(scope+reminder,size=9,color=TEAL)
    group("影像目标归属",data["assessment"].get("bindings",[]))
    # Keep one rendering of identical dated, lab and specialist records.
    detailed=[*answers,*book["timeline"],*data["labs"]["lines"],*data["labs"]["history"]]
    def repeated_claim(row, other):
        if row["refs"]!=other["refs"]:
            return False
        original=" ".join(row["text"].split())
        displayed=" ".join(other["text"].split())
        return displayed==original or displayed==original+"。请核实测量对象。"

    claims=[row for row in data["assessment"].get("display_lines",data["assessment"]["lines"]) if not any(
            repeated_claim(row,other) for other in detailed)]
    group("综合记录",claims)
    group("请确认",data["assessment"].get("questions"))
    group("上次分歧复查",book["changes"])
    if library := data.get("literature"):
        heading("文献检索记录 · 仅作背景核对，不作为病例所见")
        paragraph("检索词　"+library["query"], color=MUTED)
        if excerpt := case_archive.background(library):
            paragraph(excerpt)
        if not library["items"]:
            paragraph("本地索引不可用" if library["unavailable"] else library.get("scope_hint","未找到匹配片段"))
        for ref in library["items"]:
            status = "原文已失效" if ref["stale"] else "待人工核对"
            paragraph(f'[{ref["id"]}] {ref["title"]} · 第 {ref["page"]} 页 · {status}')
            paragraph("文档指纹 "+ref["sha256"][:16], size=9, color=MUTED)
    repeated={row["text"] for row in book["changes"]}
    if any(item["text"].startswith("未标定，仅记录像素") for item in data["assessment"].get("limits",[])):
        repeated.update(("未标定的像素读数不可与报告毫米值作差。","测量未标定，仅记录像素，不换算毫米。"))
    notices=[s for s in dict.fromkeys([*data["assessment"]["actions"],*data["warnings"],
                    *(i["message"] for i in data["issues"])]) if s not in repeated]
    if notices:
        heading("复核提示")
        for n in notices:
            paragraph(n)
    group("病例时间线",book["timeline"])
    if book["clipped"]:
        paragraph("日期超过 100 条，时间线仅列出部分记录。")
    group("病史摘录",data["labs"]["history"])
    group("检验对照",data["labs"]["lines"])
    if data["readings"]:
        heading("专科工具记录")
        for r in data["readings"]:
            reserve(45)
            paragraph("["+r["ref"]+"] "+r["model"]+"  /  "+r["via"]+"  /  "+str(r["seconds"])+" 秒",color=TEAL)
            paragraph("    ".join(r["items"]) or r["text"],12)
    gallery()
    heading("协同与复核",min(142,45+18*len(plan["jobs"])))
    paragraph(plan["goal"]+"  /  "+plan["via"]+"  /  "+plan["outcome"],color=TEAL)
    for job in plan["jobs"]:
        paragraph(names[job["role"]]+"    "+job["task"]+"    "+"、".join(job["tools"]),size=9)
    for step in plan.get("actions",[]):
        detail=" · ".join(value for value in (step["label"],step["state"],step["via"],step.get("reason")) if value)
        if step.get("after"):
            detail="接续「"+step["after"]+"」　"+detail
            detail=casebook.cited(dict(text=detail,refs=step.get("refs",[])))
        paragraph(detail,size=9)
    for task in book["tasks"]:
        paragraph(names[task["role"]]+" · "+task["tool"]+"    "+task["cause"],color=TEAL)
        for row in task["rows"]:
            paragraph(casebook.cited(row),12)
    for item in data["comparisons"]:
        if any(item["refs"]==line["refs"] and item["message"] in line["text"] for line in claims):
            continue
        paragraph(item["title"]+"    "+casebook.cited(dict(text=item["message"],refs=item["refs"])))
    for job in plan["handoffs"]:
        paragraph(names[job["sender"]]+" → "+names[job["target"]]+"    "+job["task"]+"    "+
                  casebook.cited(dict(text=job["answer"],refs=job["refs"])))
    for receipt in plan.get("receipts",[]):
        paragraph(receipt["label"]+"    "+casebook.cited(dict(text=receipt["message"],refs=receipt["refs"])),size=9)
    reviews={}
    for row in data["roles"]:
        reviews.setdefault(row["review"],[]).append(names[row["role"]])
    for review,roles in reviews.items():
        paragraph("、".join(roles)+"    "+review,size=9,color=MUTED)
    sources=["["+item["id"]+"] "+names[item["role"]]+" · "+item["label"] for item in book["manifest"]]
    heading("来源索引与证据摘录",min((len(sources)+2)//3,4)*19+38)
    for i in range(0,len(sources),3):
        paragraph("        ".join(sources[i:i+3]),size=9,color=TEAL)
    for r in data["evidence"]:
        paragraph("["+r["id"]+"] "+r["text"],size=9)
    if book["parent"]:
        reserve(36)
    paragraph("会诊编号    "+data["room"],size=8,color=MUTED)
    if book["parent"]:
        paragraph("上次会诊    "+book["parent"],size=8,color=MUTED)
    pdf.save()
    return stream.getvalue()


def mount(app, snapshots, names, *, db=None):
    @app.post("/assistant/mdt/pdf",dependencies=[Depends(dialogue.require_workbench)])
    def export(body: Export):
        data = snapshots.get(body.snapshot)
        if not data:
            raise HTTPException(410,"会诊记录已过期，请重新会诊。")
        if data["blocked"] or not body.verified:
            raise HTTPException(409,"请处理质控提示并完成人工核对。")
        if not WRITER.acquire(False):
            raise HTTPException(429,"正在生成其他报告，请稍后重试。")
        try:
            if data.get("literature"):
                data = dict(data, literature=deepcopy(data["literature"]))
                case_archive.recheck(db, data)
            content=render(data,names,approved_images(data,body))
        except ImportError:
            raise HTTPException(503,"请在工作台环境安装 PDF 导出依赖。") from None
        except (ValueError,OSError,KeyError,TypeError):
            raise HTTPException(422,"报告过长或影像与会诊记录不匹配，请检查资料。") from None
        finally:
            WRITER.release()
        return Response(content,media_type="application/pdf",headers={
            "Cache-Control":"no-store","Content-Disposition":"attachment; filename=case-report.pdf"})
