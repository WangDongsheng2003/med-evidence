"""Paginated, local visit packet. Raw questions and literature are not exported."""
from io import BytesIO
import re

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .case_pdf import FONT, INK, MUTED, TEAL, register_font
from .report_series import LABELS


class Packet:
    left, right = 40, A4[0]-40

    def __init__(self):
        register_font()
        self.stream = BytesIO()
        self.pdf = Canvas(self.stream, pagesize=A4, pageCompression=1)
        self.pdf.setTitle("复诊资料摘要")
        self.pdf.setAuthor("MedEvidence")
        self.new_page()

    def text(self, x, y, text, size=10, color=INK, *, right=False, font=FONT):
        self.pdf.setFillColor(HexColor(color))
        self.pdf.setFont(font, size)
        write = self.pdf.drawRightString if right else self.pdf.drawString
        write(x, y, text)

    def rule(self, y, start=None, end=None):
        self.pdf.setStrokeColor(HexColor("#D7E3E6"))
        self.pdf.setLineWidth(.55)
        self.pdf.line(start or self.left, y, end or self.right, y)

    def new_page(self):
        if self.pdf.getPageNumber()>100:
            raise ValueError("packet too long")
        self.text(self.left,802,"MedEvidence",15,TEAL,font="Helvetica-Bold")
        self.text(self.right,802,"复诊资料  /  人工核对稿",10,MUTED,right=True)
        self.rule(790)
        self.rule(46)
        self.text(self.left,28,"仅供资料整理与研究，读数差异不代表病情变化。请携带原始报告供专业人员核对。",8.5,MUTED)
        self.text(self.right,28,f"第 {self.pdf.getPageNumber()} 页",9,MUTED,right=True)
        self.y=770

    def fit(self, height):
        if self.y-height<51:
            self.pdf.showPage()
            self.new_page()

    def heading(self, label, after=32):
        self.fit(34+after)
        self.text(self.left,self.y-13,label,13,TEAL)
        self.rule(self.y-21)
        self.y-=29

    def paragraph(self, value, inset=0, color=INK, size=10):
        limit = self.right-self.left-inset
        words = re.findall(r"\[R[\d.L]+\]|[A-Za-z0-9+./_-]+|.", value.replace("\t"," ").replace("µ","μ"))
        line, used = "", 0
        for word in words:
            for token in ([word] if stringWidth(word,FONT,size)<=limit else word):
                span=stringWidth(token,FONT,size)
                if used+span>limit:
                    self.fit(15)
                    self.text(self.left+inset,self.y-10,line,size,color)
                    self.y-=15
                    line, used = "", 0
                line+=token
                used+=span
        if line:
            self.fit(15)
            self.text(self.left+inset,self.y-10,line,size,color)
            self.y-=15
        self.y-=3

    def track(self, number, track):
        points = track["points"]
        height=max(127,55+15*len(points))
        self.fit(height+9)
        top=self.y
        self.pdf.setFillColor(HexColor("#F0F8F7"))
        self.pdf.roundRect(self.left,top-height,self.right-self.left,height,6,stroke=0,fill=1)
        self.text(52,top-18,f'第 {number} 组   {points[0]["site"]}   报告最大径（mm）',10,TEAL)
        self.text(self.right-12,top-18,f'末次减首次   {track["total"]:+g} mm',10,TEAL,right=True)
        x0,x1=105,245
        baseline=top-height+27
        peak=max(p["mm"] for p in points)
        span=height-69
        for value in [0,peak]:
            y=baseline+value*span/peak
            self.rule(y,x0,x1)
            self.text(x0-7,y-3,f"{value:g}",8,MUTED,right=True)
        coords=[(x0+i*(x1-x0)/(len(points)-1),baseline+p["mm"]*span/peak) for i,p in enumerate(points)]
        self.pdf.setStrokeColor(HexColor(TEAL))
        self.pdf.setLineWidth(1.6)
        for a,b in zip(coords,coords[1:]):
            self.pdf.line(*a,*b)
        for i,(x,y) in enumerate(coords,1):
            self.pdf.setFillColor(HexColor(TEAL))
            self.pdf.circle(x,y,2.4,fill=1,stroke=0)
            self.text(x+2,baseline-13,str(i),8,MUTED,right=True)
        for i,row in enumerate([None]+points):
            y=top-37-i*15
            values = (str(i),row["date"],str(row["mm"]),f'{track["deltas"][i-2]:+g}' if i>1 else "—",
                      row["ref"]) if row else ("期","检查日期","最大径","较前期","来源")
            for x,text in zip([282,363,429,493,543],values):
                self.text(x,y,text,8.5,INK if row else MUTED,right=True)
        self.y-=height+9

    def record(self, item):
        self.fit(40)
        stamp=(item["kind"]+" "+item["date"]) if item["date"] else "日期待核"
        self.text(self.left,self.y-11,stamp,10,TEAL)
        self.text(164,self.y-11,LABELS[item["role"]]+(" · OCR 转录" if item["ocr"] else ""),10)
        self.text(self.right,self.y-11,item["ref"],9,MUTED,right=True)
        self.y-=17
        for r in item["rows"]:
            self.paragraph(f'[{r["key"]} 第{r["line"]}行] {r["quote"]}',10)
            if r["warnings"]:
                self.paragraph("待核  "+"，".join(r["warnings"]),10,MUTED,9)
        for note in item["notes"]:
            if not any(note["value"] in r["quote"] for r in item["rows"]):
                self.paragraph(f'[{note["ref"]}] {note["value"]}',10)
        if not item["notes"] and not item["rows"]:
            self.paragraph("未提取到可摘要的原句，请直接查看原件。",10,MUTED)
        for warning in item["warnings"]:
            self.paragraph("待核  "+warning,10,MUTED,9)
        self.y-=4


def render(data):
    out=Packet()
    out.text(40,out.y-13,"复诊资料摘要",20)
    out.text(out.right,out.y-12,f'{len(data["items"])} 份资料    /    {len(data["tracks"])} 组已配对目标',10,MUTED,right=True)
    out.y-=32
    if data["tracks"]:
        out.paragraph("横轴按检查顺序等距排列。各组分别绘制，仅展示核对后纳入的记录。",color=MUTED,size=9)
        for index,track in enumerate(data["tracks"],1):
            out.track(index,track)
    else:
        out.paragraph("本次未确认跨期配对，仅整理各份记录。",color=MUTED)
    out.heading("检查时间线与原文摘录",60)
    for item in data["items"]:
        out.record(item)
    if data.get("images"):
        out.heading("原图与报告复核", 64)
        out.paragraph("人工关联。复测只反映当前切面，不能代替报告读数，不计入趋势。",color=MUTED)
        for i,note in enumerate(data["images"]):
            out.fit(246 if data.get("previews") else 108)
            if data.get("previews"):
                from reportlab.lib.utils import ImageReader
                out.pdf.drawImage(ImageReader(data["previews"][i]),out.left,out.y-135,230,130,
                                  preserveAspectRatio=True,anchor="w")
                out.text(284,out.y-62,"缩略图仅供定位，请核查原件。",9,MUTED)
                out.text(284,out.y-80,"黄色线段为手动复测（如有）。",9,MUTED)
                out.y-=144
            for n,line in enumerate(note.splitlines()):
                out.paragraph(line,color=TEAL if not n else INK)
            out.y-=9
    if data["checks"]:
        out.heading("跨科核对与待确认事项")
        for check in data["checks"]:
            out.paragraph(check["title"]+"  ·  "+check["message"]+"  "+" ".join("["+r+"]" for r in check["refs"]))
    out.heading("复诊时可向医生核实",48)
    if any(item["rows"] for item in data["items"]):
        out.paragraph("各期记录能否对应到同一目标？检查切面、单位和测量方法是否可比？")
    if any(item["role"]=="pathology" for item in data["items"]):
        out.paragraph("取材部位、送检单与病理标本能否逐一对应？")
    out.paragraph("还有哪些资料需要补充或更正？下次就诊需要带哪些原件？")
    out.paragraph("R 为导入序号，L 为原文行号，R1.1 表示第 1 份资料的第 1 条候选。",color=MUTED,size=8.5)
    out.pdf.save()
    return out.stream.getvalue()
