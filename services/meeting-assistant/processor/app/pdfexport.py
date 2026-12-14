"""Export a transcript to PDF: metadata on top, the original text with mis-heard words struck through and the correction next to them, the summary below."""
from __future__ import annotations

import io
import json
import os
from datetime import datetime
from xml.sax.saxutils import escape

import reportlab
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import textdiff
from .pipeline import fmt_time

_FONTS = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
_registered = False
GREEN, RED, MUTED, INK = "#15803d", "#b91c1c", "#667085", "#1b1f27"


def _fonts() -> None:
    global _registered
    if _registered:
        return
    for name, f in (("Vera", "Vera.ttf"), ("Vera-Bold", "VeraBd.ttf"), ("Vera-Italic", "VeraIt.ttf"), ("Vera-BoldItalic", "VeraBI.ttf")):
        pdfmetrics.registerFont(TTFont(name, os.path.join(_FONTS, f)))
    pdfmetrics.registerFontFamily("Vera", normal="Vera", bold="Vera-Bold", italic="Vera-Italic", boldItalic="Vera-BoldItalic")
    _registered = True


def _esc(s: str) -> str:
    return escape(s or "")


def diff_markup(original: str, corrected: str) -> str:
    """Original words that were wrong are struck through; the LLM correction is written in bold green next to them."""
    parts = []
    for tag, old, new in textdiff.word_diff(original, corrected):
        if tag == "same":
            parts.append(_esc(" ".join(new)))
        elif tag == "replace":
            parts.append(f'<strike><font color="{RED}">{_esc(" ".join(old))}</font></strike> <font color="{GREEN}"><b>{_esc(" ".join(new))}</b></font>')
        elif tag == "delete":
            parts.append(f'<strike><font color="{RED}">{_esc(" ".join(old))}</font></strike>')
        else:
            parts.append(f'<font color="{GREEN}"><b>{_esc(" ".join(new))}</b></font>')
    return " ".join(p for p in parts if p)


def build_pdf(m, utts: list[dict], extra: dict | None = None) -> bytes:
    """m: meeting row (sqlite Row/dict). utts: [{t, speaker, text, source, caption_text}]. extra: {models: [...], engines: [...]}."""
    _fonts()
    extra = extra or {}
    summary = json.loads(m["summary"]) if m["summary"] else None
    base = ParagraphStyle("base", fontName="Vera", fontSize=9.5, leading=14, textColor=colors.HexColor(INK), alignment=TA_LEFT)
    s = {
        "title": ParagraphStyle("title", parent=base, fontName="Vera-Bold", fontSize=18, leading=22, spaceAfter=2),
        "h2": ParagraphStyle("h2", parent=base, fontName="Vera-Bold", fontSize=12, leading=16, spaceBefore=14, spaceAfter=6, textColor=colors.HexColor("#1d4ed8")),
        "muted": ParagraphStyle("muted", parent=base, fontSize=8.5, leading=12, textColor=colors.HexColor(MUTED)),
        "utt": ParagraphStyle("utt", parent=base, spaceAfter=5, leftIndent=0),
        "bullet": ParagraphStyle("bullet", parent=base, leftIndent=12, bulletIndent=2, spaceAfter=3),
        "cell": ParagraphStyle("cell", parent=base, fontSize=9, leading=12),
    }
    when = datetime.fromtimestamp(m["created_at"]).strftime("%d %B %Y, %H:%M")
    topic = (summary or {}).get("topic") or m["title"]
    n_fix = sum(1 for u in utts if u.get("caption_text"))
    spk = sorted({u["speaker"] for u in utts})

    story = [Paragraph(_esc(m["title"]), s["title"]), Paragraph("Meeting transcript and summary", s["muted"]), Spacer(1, 8)]
    meta = [
        ["Date", when],
        ["Topic", topic],
        ["Duration", fmt_time(m["duration_sec"])],
        ["Source", {"tab": "Browser tab recording", "upload": "Uploaded file", "bot": "Bot/extension"}.get(m["source"], m["source"])],
        ["Speakers", ", ".join(spk) if spk else "-"],
        ["Engine", ", ".join(extra.get("models") or extra.get("engines") or ["-"])],
        ["Corrections", f"{n_fix} of {len(utts)} utterances corrected (AI or glossary)" if n_fix else "no corrections"],
    ]
    if extra.get("org"):
        meta.insert(1, ["Organization", extra["org"]])
        if extra.get("glossary_replaced"):
            meta.append(["Glossary", f"{extra['glossary_replaced']} words replaced automatically from the {extra['org']} glossary"])
    t = Table([[Paragraph(f"<b>{_esc(k)}</b>", s["cell"]), Paragraph(_esc(v), s["cell"])] for k, v in meta], colWidths=[28 * mm, 142 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#e3e6ec")),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f6f7f9"))]))
    story += [t, Paragraph("Transcript", s["h2"])]
    if n_fix:
        story.append(Paragraph(f'Original text as heard. Mis-heard words are <strike><font color="{RED}">struck through</font></strike>, '
                               f'with the AI or glossary correction in <font color="{GREEN}"><b>bold green</b></font> next to them.', s["muted"]))
        story.append(Spacer(1, 6))
    for u in utts:
        body = diff_markup(u["caption_text"], u["text"]) if u.get("caption_text") else _esc(u["text"])
        story.append(Paragraph(f'<font color="{MUTED}">[{fmt_time(u["t"])}]</font> <b>{_esc(u["speaker"])}:</b> {body}', s["utt"]))
    if not utts:
        story.append(Paragraph("No speech was detected.", s["muted"]))

    story.append(Paragraph("Summary", s["h2"]))
    if summary:
        if summary.get("topic"):
            story.append(Paragraph(f"<b>Topic:</b> {_esc(summary['topic'])}", s["utt"]))
        if summary.get("executive_summary"):
            story.append(Paragraph(_esc(summary["executive_summary"]), s["utt"]))
        for title, items in (("Key points", summary.get("key_points") or []), ("Decisions", summary.get("key_decisions") or [])):
            if items:
                story.append(Paragraph(f"<b>{title}</b>", ParagraphStyle("sub", parent=base, spaceBefore=6, spaceAfter=3)))
                story += [Paragraph(_esc(x), s["bullet"], bulletText="•") for x in items]
        for sec in summary.get("custom_sections") or []:
            if not sec.get("items"):
                continue
            story.append(Paragraph(f"<b>{_esc(sec['title'])}</b>", ParagraphStyle("sub3", parent=base, spaceBefore=8, spaceAfter=3)))
            for it in sec["items"]:
                at = f' <font color="{MUTED}">[{_esc(it["at"])}]</font>' if it.get("at") else ""
                block = [Paragraph(f"<b>{_esc(it['title'])}</b>{at}", ParagraphStyle("it", parent=base, spaceBefore=4, spaceAfter=1))]
                if it.get("detail"):
                    block.append(Paragraph(_esc(it["detail"]), ParagraphStyle("itd", parent=base, leftIndent=8 * mm, spaceAfter=1)))
                if it.get("example"):
                    block.append(Paragraph(f'<font color="{MUTED}"><i>Example:</i></font> {_esc(it["example"])}',
                                           ParagraphStyle("itx", parent=base, leftIndent=8 * mm, spaceAfter=2)))
                story.append(KeepTogether(block))
        acts = summary.get("action_items") or []
        if acts:
            story.append(Paragraph("<b>Action items</b>", ParagraphStyle("sub2", parent=base, spaceBefore=6, spaceAfter=3)))
            rows = [[Paragraph("<b>Task</b>", s["cell"]), Paragraph("<b>Assignee</b>", s["cell"]), Paragraph("<b>Due date</b>", s["cell"])]]
            rows += [[Paragraph(_esc(a["task"]), s["cell"]), Paragraph(_esc(a.get("assignee") or "-"), s["cell"]), Paragraph(_esc(a.get("due_date") or "-"), s["cell"])] for a in acts]
            at = Table(rows, colWidths=[100 * mm, 40 * mm, 30 * mm], repeatRows=1)
            at.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#e3e6ec")),
                                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f6f7f9"))]))
            story.append(KeepTogether(at))
    else:
        story.append(Paragraph(_esc(m["note"] or "No summary available yet."), s["muted"]))

    buf = io.BytesIO()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Vera", 7.5)
        canvas.setFillColor(colors.HexColor(MUTED))
        canvas.drawString(20 * mm, 10 * mm, f"{m['title'][:70]}")
        canvas.drawRightString(190 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                      title=m["title"], author="Meeting Assistant").build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
