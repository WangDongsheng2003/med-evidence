"""Regenerate the synthetic test fixture with ReportLab."""
from pathlib import Path
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.colors import HexColor

PAGES = [
    ("测量输出字段", "AREA  /  01", "测量面积以工具输出为准。", [
        "有效的行列间距与匹配的图像尺寸允许换算面积。",
        "面积等于前景像素数乘以行间距和列间距。",
    ], "100 px  x  0.5 mm  x  0.5 mm  =  25 mm²"),
    ("缺少像素间距", "SPACING  /  02", "无法换算时，保留前景像素数。", [
        "像素间距缺失或无效时，不输出平方毫米面积。",
        "请核对渲染元数据中的行间距和列间距。",
    ], "PixelSpacing   /   pixel_spacing_mm"),
    ("图像尺寸不匹配", "SIZE  /  03", "先核对掩膜和源图像的宽度与高度。", [
        "掩膜尺寸与渲染元数据不一致时，暂停面积换算。",
        "即使有间距记录，也应先核对两者的图像尺寸。",
    ], "mask 32 x 32   /   metadata 64 x 64"),
]


def build(path):
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pdf = Canvas(str(path), pagesize=(460, 322), invariant=1)
    pdf.setTitle("MedEvidence | Synthetic measurement manual")
    pdf.setAuthor("MedEvidence")
    for title, code, lead, body, sample in PAGES:
        def line(x, y, value, size, face="STSong-Light", color="#142D40"):
            pdf.setFillColor(HexColor(color))
            pdf.setFont(face, size)
            pdf.drawString(x, y, value)
        pdf.setFillColor(HexColor("#116B61"))
        pdf.rect(0, 314, 460, 8, fill=1, stroke=0)
        line(28, 280, "MedEvidence    /    TEST MANUAL", 10, "Helvetica-Bold", "#116B61")
        line(353, 280, code, 10, "Helvetica-Bold", "#116B61")
        line(28, 229, title, 26)
        line(28, 191, lead, 16)
        for i, text in enumerate(body):
            line(28, 159 - 23 * i, text, 13)
        pdf.setFillColor(HexColor("#E9F5F3"))
        pdf.roundRect(28, 63, 404, 46, 6, fill=1, stroke=0)
        line(42, 81, sample, 13, "Helvetica", "#116B61")
        line(28, 24, "合成测试手册   /   仅用于演示软件行为", 10, color="#506476")
        line(404, 24, "v 1.0", 10, "Helvetica", "#506476")
        pdf.showPage()
    pdf.save()


if __name__ == "__main__":
    build(Path(__file__).with_name("manual.pdf"))
