"""Audit report as a PDF, built with ReportLab (pure Python, works on Windows)."""

import io

from django.conf import settings
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

INK = colors.HexColor("#1f2933")
MUTED = colors.HexColor("#616e7c")
ACCENT = colors.HexColor("#1f4e79")
LINE = colors.HexColor("#d9dee3")


def _styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("t", parent=base["Title"], fontSize=20, textColor=INK, alignment=TA_LEFT, spaceAfter=4),
        "sub": ParagraphStyle("s", parent=base["Normal"], fontSize=10, textColor=MUTED, spaceAfter=10),
        "h": ParagraphStyle("h", parent=base["Heading3"], fontSize=12, textColor=ACCENT, spaceBefore=10, spaceAfter=3),
        "body": ParagraphStyle("b", parent=base["Normal"], fontSize=10, leading=14, textColor=INK, spaceAfter=4),
        "small": ParagraphStyle("sm", parent=base["Normal"], fontSize=8.5, leading=11, textColor=MUTED),
    }


def build_audit_pdf(lead):
    business = lead.business
    run = lead.latest_run
    findings = list(run.findings.all()) if run else []
    st = _styles()
    cfg = settings.SCOUT
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm,
                            title=f"Website check: {business.name}")
    story = [
        Paragraph(f"Website check: {escape(business.name)}", st["title"]),
        Paragraph(
            escape(f"{business.website or 'No website found'}  |  Checked {timezone.localtime(run.created_at):%d %B %Y}" if run else "Not checked yet"),
            st["sub"],
        ),
    ]
    if findings:
        story.append(Paragraph(f"We found <b>{len(findings)}</b> thing(s) worth fixing. The most important come first.", st["body"]))
        for i, f in enumerate(findings, 1):
            info = f.info
            story.append(Paragraph(f"{i}. {escape(f.title)}", st["h"]))
            if f.detail:
                story.append(Paragraph(f"<b>What we saw:</b> {escape(f.detail)}", st["body"]))
            if info:
                story.append(Paragraph(f"<b>Why it matters:</b> {escape(info.why)}", st["body"]))
                story.append(Paragraph(f"<b>What fixing it involves:</b> {escape(info.fix)}", st["body"]))
    else:
        story.append(Paragraph("No issues found in this check. Nice work.", st["body"]))

    if run:
        facts = [
            ["Loads", "Yes" if run.reachable else "No"],
            ["HTTPS", "Yes" if run.https_ok else "No"],
            ["Certificate expires", run.ssl_expires.strftime("%d %b %Y") if run.ssl_expires else "Not checked"],
            ["Response time", f"{run.response_ms} ms" if run.response_ms is not None else "Not measured"],
            ["Mobile speed score (Google)", f"{run.pagespeed_mobile}/100" if run.pagespeed_mobile is not None else "Not measured"],
        ]
        story += [Spacer(1, 8), Paragraph("Quick facts", st["h"])]
        table = Table(facts, colWidths=[60 * mm, 100 * mm])
        table.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 9.5),
            ("TEXTCOLOR", (0, 0), (-1, -1), INK),
            ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(table)

    sender = ", ".join(p for p in [cfg["SENDER_NAME"], cfg["SENDER_BUSINESS"], cfg["SENDER_WEBSITE"], cfg["SENDER_EMAIL"]] if p)
    story += [
        Spacer(1, 14),
        Paragraph(
            escape(f"Prepared by {sender or 'an independent developer'}. Based on publicly visible "
                   "information from the homepage and Google PageSpeed Insights at the time of checking. "
                   "Business data may include information (c) OpenStreetMap contributors (ODbL)."),
            st["small"],
        ),
    ]
    doc.build(story)
    return buf.getvalue()
