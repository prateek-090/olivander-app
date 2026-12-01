"""Render Markdown solutions into a clean A4 PDF using reportlab (pure Python)."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (ListFlowable, ListItem, Paragraph, Preformatted, SimpleDocTemplate,
                                Spacer, Table, TableStyle, XPreformatted)
from reportlab.lib.fonts import addMapping

import config

FONT_DIR = config.BASE_DIR / "fonts"
pdfmetrics.registerFont(TTFont("DV", str(FONT_DIR / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DV-B", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
pdfmetrics.registerFont(TTFont("DV-I", str(FONT_DIR / "DejaVuSans-Oblique.ttf")))
pdfmetrics.registerFont(TTFont("DV-BI", str(FONT_DIR / "DejaVuSans-BoldOblique.ttf")))
pdfmetrics.registerFont(TTFont("DVM", str(FONT_DIR / "DejaVuSansMono.ttf")))
addMapping("DV", 0, 0, "DV")
addMapping("DV", 1, 0, "DV-B")
addMapping("DV", 0, 1, "DV-I")
addMapping("DV", 1, 1, "DV-BI")

BODY = ParagraphStyle("body", fontName="DV", fontSize=10.5, leading=15, alignment=TA_LEFT, spaceAfter=3)
H1 = ParagraphStyle("h1", parent=BODY, fontName="DV-B", fontSize=15, leading=20, spaceBefore=10, spaceAfter=6,
                    textColor=colors.HexColor("#1a237e"))
H2 = ParagraphStyle("h2", parent=BODY, fontName="DV-B", fontSize=13, leading=18, spaceBefore=10, spaceAfter=4,
                    textColor=colors.HexColor("#283593"))
H3 = ParagraphStyle("h3", parent=BODY, fontName="DV-B", fontSize=11.5, leading=16, spaceBefore=6, spaceAfter=3)
CODE = ParagraphStyle("code", fontName="DVM", fontSize=8.8, leading=11.5, backColor=colors.HexColor("#f4f5f7"),
                      borderColor=colors.HexColor("#d0d4da"), borderWidth=0.5, borderPadding=5,
                      spaceBefore=4, spaceAfter=8, leftIndent=4, rightIndent=4)
META = ParagraphStyle("meta", parent=BODY, fontSize=9.5, leading=13)


def sanitize(name: str, limit: int = 60) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^\w\-]+", "_", name or "untitled")).strip("_")[:limit] or "untitled"


def _strip_emoji(text: str) -> str:
    """DejaVu lacks colour-emoji glyphs; map common ones and drop the rest."""
    text = text.replace("✅", "✓").replace("❌", "✗").replace("️", "")
    return re.sub(r"[\U00010000-\U0010FFFF]", "", text)


def _inline(text: str) -> str:
    """Escape + convert **bold**, *italic*, `code` to reportlab mini-markup."""
    t = escape(text)
    t = re.sub(r"`([^`]+)`", r'<font face="DVM" backColor="#eef0f3">\1</font>', t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<i>\1</i>", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<link href="\2" color="blue">\1</link>', t)
    return t


def _wrap_code(code: str, width: int = 92) -> str:
    out = []
    for line in code.splitlines() or [""]:
        line = line.replace("\t", "    ")
        while len(line) > width:
            out.append(line[:width])
            line = "  ↪ " + line[width:]
        out.append(line)
    return "\n".join(out)


def markdown_to_flowables(md: str) -> list:
    flow: list = []
    lines = md.replace("\r\n", "\n").split("\n")
    i, bullets, numbered, para = 0, [], [], []

    def flush_para():
        if para:
            flow.append(Paragraph(_inline(" ".join(para)), BODY))
            para.clear()

    def flush_lists():
        nonlocal bullets, numbered
        if bullets:
            flow.append(ListFlowable([ListItem(Paragraph(_inline(b), BODY), leftIndent=12) for b in bullets],
                                     bulletType="bullet", start="•", leftIndent=14, bulletFontName="DV"))
            bullets = []
        if numbered:
            flow.append(ListFlowable([ListItem(Paragraph(_inline(n), BODY), leftIndent=14) for n in numbered],
                                     bulletType="1", leftIndent=16, bulletFontName="DV"))
            numbered = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_para(); flush_lists()
            code, i = [], i + 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i]); i += 1
            flow.append(Preformatted(_wrap_code("\n".join(code)), CODE))
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", stripped)
        if m:
            flush_para(); flush_lists()
            level = len(m.group(1))
            flow.append(Paragraph(_inline(m.group(2)), H1 if level == 1 else H2 if level == 2 else H3))
        elif re.match(r"^[-*+]\s+", stripped):
            flush_para()
            if numbered: flush_lists()
            bullets.append(re.sub(r"^[-*+]\s+", "", stripped))
        elif re.match(r"^\d+[.)]\s+", stripped):
            flush_para()
            if bullets: flush_lists()
            numbered.append(re.sub(r"^\d+[.)]\s+", "", stripped))
        elif re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            flush_para(); flush_lists(); flow.append(Spacer(1, 6))
        elif stripped.startswith("|") and stripped.endswith("|"):
            flush_para(); flush_lists()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.match(r"^:?-{2,}:?$", c) for c in cells):
                    rows.append([Paragraph(_inline(c), META) for c in cells])
                i += 1
            if rows:
                ncol = max(len(r) for r in rows)
                rows = [r + [""] * (ncol - len(r)) for r in rows]
                t = Table(rows, repeatRows=1, hAlign="LEFT")
                t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                                       ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eaf6")),
                                       ("VALIGN", (0, 0), (-1, -1), "TOP")]))
                flow.append(t)
            continue
        elif not stripped:
            flush_para(); flush_lists()
        else:
            if bullets or numbered:
                flush_lists()
            # keep step-by-step lines on their own line (handwriting friendly)
            flush_para()
            para.append(stripped)
            flush_para()
        i += 1
    flush_para(); flush_lists()
    return flow


def build_pdf(course: str, title: str, due: str | None, markdown: str, status_line: str = "",
              out_dir: Path | None = None) -> Path:
    out_dir = out_dir or config.SOLUTION_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{sanitize(course, 30)}_{sanitize(title)}.pdf"

    due_txt = "—"
    if due:
        try:
            due_txt = datetime.fromisoformat(due).strftime("%d %b %Y, %H:%M UTC")
        except ValueError:
            due_txt = due

    header = Table([
        [Paragraph(f"<b>Course:</b> {escape(course)}", META), Paragraph(f"<b>Due:</b> {escape(due_txt)}", META)],
        [Paragraph(f"<b>Title:</b> {escape(title)}", META), Paragraph(escape(_strip_emoji(status_line)), META)],
    ], colWidths=[110 * mm, 64 * mm])
    header.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#3949ab")),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f5f6fd")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))

    def on_page(canvas, doc):
        canvas.saveState()
        canvas.setFont("DV", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawString(18 * mm, 10 * mm, f"{course} — {title}"[:95])
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=18 * mm, title=title, author="Olivander")
    story = [header, Spacer(1, 8), *markdown_to_flowables(_strip_emoji(markdown))]
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return path
