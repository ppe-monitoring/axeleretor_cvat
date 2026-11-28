"""Построение PDF-отчёта по нарушениям (reportlab)."""
from io import BytesIO
from xml.sax.saxutils import escape

from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

FONT = "DejaVu"
FONT_PATH = settings.BASE_DIR / "assets" / "fonts" / "DejaVuSans.ttf"


def _register_font():
    if FONT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT, str(FONT_PATH)))


def build_violations_pdf(*, title, period, total, summary_lines, header, rows, note=None) -> bytes:
    _register_font()
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), title=title,
                            leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm)
    h1 = ParagraphStyle("h1", fontName=FONT, fontSize=16, leading=20, spaceAfter=4)
    body = ParagraphStyle("body", fontName=FONT, fontSize=10, leading=14)
    cell = ParagraphStyle("cell", fontName=FONT, fontSize=8, leading=10)
    head = ParagraphStyle("head", parent=cell, textColor=colors.white)

    def p(text, style):                 # escape: имена с < и & иначе ломают разметку
        return Paragraph(escape(str(text)), style)

    story = [p(title, h1), p(period, body), p(f"Всего нарушений: {total}", body)]
    story += [p(line, body) for line in summary_lines]
    if note:
        story.append(p(note, body))
    story.append(Spacer(1, 5 * mm))

    data = [[p(h, head) for h in header]] + [[p(c, cell) for c in row] for row in rows]
    widths = [12, 32, 32, 35, 35, 40, 35, 18, 34]    # мм, в сумме 273 = ширина A4 landscape минус поля
    table = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#7B5EA7")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1EDF7")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#BBBBBB")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(table)
    doc.build(story)
    return buf.getvalue()