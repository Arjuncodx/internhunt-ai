"""Clean, airy one-page resume rendered per job (ReportLab, no LaTeX needed on the runner)."""
import re
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .common import MASTER

INK = colors.black   # black only: text, headings, rules and links
MUTED = colors.black
ACCENT = colors.black

S = {
    "name": ParagraphStyle("name", fontName="Helvetica-Bold", fontSize=19, leading=23, alignment=TA_CENTER, textColor=INK),
    "contact": ParagraphStyle("contact", fontName="Helvetica", fontSize=9.2, leading=13, alignment=TA_CENTER, textColor=MUTED),
    "h": ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=10.5, leading=13, textColor=ACCENT, spaceBefore=11),
    "b": ParagraphStyle("b", fontName="Helvetica", fontSize=10.5, leading=14.4, textColor=INK),
    "bold": ParagraphStyle("bold", fontName="Helvetica-Bold", fontSize=10.5, leading=13.8, textColor=INK),
    "right": ParagraphStyle("right", fontName="Helvetica", fontSize=9.2, leading=13.5, textColor=MUTED, alignment=2),
    "url": ParagraphStyle("url", fontName="Helvetica", fontSize=9.5, leading=12.5, textColor=INK),
    "it": ParagraphStyle("it", fontName="Helvetica-Oblique", fontSize=9.2, leading=12.5, textColor=MUTED),
}


def _esc(t, bold_numbers=False):
    t = (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = t.replace("-&gt;", "&rarr;")
    if bold_numbers:  # only standalone metrics like 2.52 m, 67.5%, 240
        t = re.sub(r"(?<![A-Za-z0-9.\-/])(\d+(?:\.\d+)?(?:\s?m\b|%|x\b)?)(?![A-Za-z0-9])", r"<b>\1</b>", t)
    return t


def _section(title):
    return [Paragraph(title.upper(), S["h"]),
            HRFlowable(width="100%", thickness=0.6, color=ACCENT, spaceBefore=1, spaceAfter=4)]


def _row(left, right, lstyle="bold"):
    t = Table([[Paragraph(left, S[lstyle]), Paragraph(right, S["right"])]], colWidths=["72%", "28%"])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    return t


def _bullets(texts):
    return ListFlowable([ListItem(Paragraph(_esc(t, True), S["b"]), leftIndent=11, value="•") for t in texts],
                        bulletType="bullet", start="•", leftIndent=11, bulletFontSize=8, spaceBefore=2, spaceAfter=3)


def render(pack, contact_email, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=17 * mm, rightMargin=17 * mm,
                            topMargin=14 * mm, bottomMargin=13 * mm,
                            title=f"{MASTER['name']} - Resume", author=MASTER["name"])
    m = MASTER
    f = [Paragraph(m["name"], S["name"]), Spacer(1, 3),
         Paragraph(f"{m['location']} &nbsp;|&nbsp; {m['phone']} &nbsp;|&nbsp; "
                   f"<link href='mailto:{contact_email}' color='#000000'>{contact_email}</link>", S["contact"]),
         Paragraph(f"<link href='https://{m['github']}' color='#000000'>{m['github']}</link> &nbsp;|&nbsp; "
                   f"<link href='https://{m['linkedin']}' color='#000000'>{m['linkedin']}</link>", S["contact"]),
         Spacer(1, 2)]

    f += _section("Education")
    for e in m["education"]:
        f.append(_row(f"<b>{_esc(e['school'])}</b>", e["years"]))
        line = e["degree"] + (f" &nbsp;&middot;&nbsp; {e['detail']}" if e["detail"] else "")
        f += [Paragraph(line, S["b"]), Spacer(1, 3)]

    f += _section("Technical Skills")
    for rid in pack["skill_rows"]:
        r = m["skills"][rid]
        f.append(Paragraph(f"<b>{r['label']}:</b> {_esc(', '.join(r['items']))}", S["b"]))
    f.append(Spacer(1, 2))

    f += _section("Projects")
    order = pack["bullet_order"]
    for p in m["projects"]:
        title = f"<b>{_esc(p['title'])}</b>"
        f.append(_row(title, p["dates"]))
        if p.get("link"):  # repo URL as plain black text under the title
            f.append(Paragraph(f"<link href='https://{p['link']}' color='#000000'>{_esc(p['link'])}</link>", S["url"]))
        f.append(Paragraph(_esc(p["stack"]) + (f" &nbsp;&middot;&nbsp; <i>{_esc(p['note'])}</i>" if p.get("note") else ""), S["it"]))
        ids = [b for b in order if b in {x["id"] for x in p["bullets"]}]
        f.append(_bullets([pack["bullets"][b] for b in ids]))

    f += _section("Experience")
    for e in m["experience"]:
        f.append(_row(f"<b>{e['company']}</b> &nbsp;&middot;&nbsp; {e['role']} &nbsp;&middot;&nbsp; {e['location']}", e["dates"]))
        ids = [b for b in order if b in {x["id"] for x in e["bullets"]}]
        f.append(_bullets([pack["bullets"][b] for b in ids]))

    if m.get("certifications"):
        f += _section("Certifications")
        f.append(Paragraph(" &nbsp;&middot;&nbsp; ".join(_esc(c) for c in m["certifications"]), S["b"]))

    doc.build(f)
    return path
