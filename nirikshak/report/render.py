"""Render an 8D report JSON into a PDF.

    python -m nirikshak.report.render [report.json] [out.pdf]

Image paths in the JSON (drift_chart_path, heatmap_paths, parts[].heatmap_path)
are resolved relative to the JSON file's directory unless absolute.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (Image, KeepTogether, ListFlowable, ListItem, PageBreak,
                                Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

SECTIONS = [
    ("D1_team", "D1", "Team"),
    ("D2_problem", "D2", "Problem description"),
    ("D3_containment", "D3", "Interim containment"),
    ("D4_root_cause", "D4", "Root cause"),
    ("D5_corrective_action", "D5", "Permanent corrective action"),
    ("D6_implementation_validation", "D6", "Implementation and validation"),
    ("D7_prevent_recurrence", "D7", "Prevent recurrence"),
    ("D8_closure", "D8", "Closure"),
]
EVIDENCE_KEYS = ["parts", "drift_window", "drift_chart_path", "heatmap_paths", "containment_list"]

NAVY = colors.HexColor("#1d3557")
ACCENT = colors.HexColor("#e76f51")
GREY = colors.HexColor("#6c757d")
LIGHT = colors.HexColor("#f1f3f5")
RULE = colors.HexColor("#ced4da")
OK = colors.HexColor("#2a9d8f")
BAD = colors.HexColor("#d62828")

PAGE_W, PAGE_H = A4
MARGIN = 1.8 * cm
CONTENT_W = PAGE_W - 2 * MARGIN


def validate(report: dict) -> None:
    """Raise ValueError if any D-section or evidence field is missing."""
    missing = [k for k, _, _ in SECTIONS if k not in report]
    ev = report.get("evidence", {})
    missing += [f"evidence.{k}" for k in EVIDENCE_KEYS if k not in ev]
    if "complaint" not in report:
        missing.append("complaint")
    if missing:
        raise ValueError(f"8D JSON missing: {', '.join(missing)}")


# --- styles -----------------------------------------------------------------
_ss = getSampleStyleSheet()
S = {
    "title": ParagraphStyle("title", parent=_ss["Title"], fontName="Helvetica-Bold", fontSize=20,
                            textColor=NAVY, alignment=TA_LEFT, spaceAfter=2),
    "subtitle": ParagraphStyle("subtitle", fontName="Helvetica", fontSize=10, textColor=GREY, spaceAfter=10),
    "h1": ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=13, textColor=colors.white, leading=16),
    "h2": ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=10, textColor=NAVY, spaceBefore=6, spaceAfter=3),
    "body": ParagraphStyle("body", fontName="Helvetica", fontSize=9.5, leading=13, spaceAfter=4),
    "small": ParagraphStyle("small", fontName="Helvetica", fontSize=8, leading=10),
    "smallred": ParagraphStyle("smallred", fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=BAD),
    "smallb": ParagraphStyle("smallb", fontName="Helvetica-Bold", fontSize=8, leading=10),
    "cap": ParagraphStyle("cap", fontName="Helvetica-Oblique", fontSize=8, textColor=GREY, leading=10,
                          spaceAfter=6),
    "ev": ParagraphStyle("ev", fontName="Helvetica", fontSize=8, textColor=GREY, leading=10,
                         spaceBefore=2, spaceAfter=4),
}


def P(text, style="body"):
    return Paragraph(escape(str(text)), S[style])


def _hhmm(ts: str) -> str:
    return ts[11:16] if ts and len(ts) >= 16 else str(ts)


def _table(rows, widths, header=True, font=8.5, zebra=True, red_rows=()):
    def style_for(i):
        return "smallb" if header and i == 0 else ("smallred" if i in red_rows else "small")
    data = [[c if not isinstance(c, str) else Paragraph(escape(c), S[style_for(i)])
             for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTSIZE", (0, 0), (-1, -1), font),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("LINEBELOW", (0, 0), (-1, 0), 0.8, NAVY)]
    if zebra:
        style += [("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fafbfc")])]
    t.setStyle(TableStyle(style))
    return t


def _section_header(code, title):
    t = Table([[Paragraph(f"{code}", S["h1"]), Paragraph(escape(title), S["h1"])]],
              colWidths=[1.4 * cm, CONTENT_W - 1.4 * cm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, 0), ACCENT),
        ("BACKGROUND", (1, 0), (1, 0), NAVY),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
    ]))
    return t


def _evidence_line(refs):
    if not refs:
        return []
    return [Paragraph("<b>Evidence:</b> " + " &middot; ".join(escape(str(r)) for r in refs), S["ev"])]


def _provenance_line(written_by):
    if not written_by:
        return []
    return [Paragraph("<b>Narrative written by:</b> " + escape(str(written_by)), S["ev"])]


def _image(path: Path, width: float):
    if not path.exists():
        return P(f"[missing image: {path.name}]", "cap")
    iw, ih = ImageReader(str(path)).getSize()
    return Image(str(path), width=width, height=width * ih / iw)


def _actions(actions):
    rows = [["#", "Action", "Owner", "Due"]]
    rows += [[str(i), a["action"], a.get("owner", ""), a.get("due", "")] for i, a in enumerate(actions, 1)]
    return _table(rows, [0.7 * cm, CONTENT_W - 6.2 * cm, 3 * cm, 2.5 * cm])


def _bullets(items):
    return ListFlowable([ListItem(P(i), leftIndent=12) for i in items], bulletType="1",
                        bulletFontSize=9, leftIndent=14)


# --- sections ---------------------------------------------------------------
def _d1(sec, rep, base):
    rows = [["Name", "Role", "Function"]] + [[m["name"], m["role"], m["function"]] for m in sec["members"]]
    return [_table(rows, [4.5 * cm, 4.5 * cm, CONTENT_W - 9 * cm])]


def _d2(sec, rep, base):
    out = [P(sec["summary"])]
    if sec.get("is_is_not"):
        out.append(P("Is / Is not", "h2"))
        rows = [["", "Is", "Is not"]] + [[r["q"], r["is"], r["is_not"]] for r in sec["is_is_not"]]
        out.append(_table(rows, [2.3 * cm, (CONTENT_W - 2.3 * cm) / 2, (CONTENT_W - 2.3 * cm) / 2]))
    ev = rep["evidence"]
    out.append(P("Affected parts (ledger)", "h2"))
    rows = [["Part ID", "Inspected", "Score", "Verdict", "Vib RMS"]]
    rows += [[p["part_id"], p["ts"].replace("T", " "), f"{p['score']:.3f}", p["verdict"],
              f"{p.get('vib_rms', float('nan')):.2f}"] for p in ev["parts"]]
    out.append(_table(rows, [3 * cm, 4.5 * cm, 2.5 * cm, 2.5 * cm, CONTENT_W - 12.5 * cm]))
    paths = ev.get("heatmap_paths") or [p["heatmap_path"] for p in ev["parts"] if p.get("heatmap_path")]
    if paths:
        out.append(P("Anomaly heatmaps", "h2"))
        ncol = 3 if len(paths) >= 3 else max(len(paths), 2)
        cw = CONTENT_W / ncol
        cells = [_image(base / p, cw - 0.2 * cm) for p in paths]
        cells += [""] * (-len(cells) % ncol)
        grid = Table([cells[i:i + ncol] for i in range(0, len(cells), ncol)], colWidths=[cw] * ncol)
        grid.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        out += [grid, P("Heatmaps from the inspection station at the time of capture, retrieved by image hash from the ledger.", "cap")]
    return out


def _d3(sec, rep, base):
    cl = rep["evidence"]["containment_list"]
    n_pass = sum(1 for c in cl if c["verdict"] == "PASS")
    n_rej = len(cl) - n_pass
    w = rep["evidence"]["drift_window"]
    out = [P(sec["summary"]), _actions(sec["actions"]), Spacer(1, 6)]
    box = _table([["Drift window", "Suspect PASS parts", "Station rejects held", "Full list"],
                  [f"{w['start'].replace('T', ' ')} to {_hhmm(w['end'])}  ({w.get('start_part', '')} - {w.get('end_part', '')})",
                   str(n_pass), str(n_rej), "Annex A"]],
                 [6.5 * cm, 3.5 * cm, 3.5 * cm, CONTENT_W - 13.5 * cm], zebra=False)
    return out + [box]


def _d4(sec, rep, base):
    ev = rep["evidence"]
    out = [P(sec["statement"])]
    if sec.get("leading_signal"):
        w = ev["drift_window"]
        out.append(Paragraph(f"<b>Leading signal:</b> {escape(sec['leading_signal'])} "
                             f"(left baseline {escape(_hhmm(w.get('leading_signal_ts', '')))}, "
                             f"drift alert {escape(_hhmm(w.get('alert_ts', '')))})", S["body"]))
    out.append(KeepTogether([_image(base / ev["drift_chart_path"], CONTENT_W),
                             P("Figure: rolling mean of PASS anomaly scores and vibration RMS for the lot. "
                               "Shaded band = drift window.", "cap")]))
    if sec.get("five_why"):
        out += [P("5-Why analysis", "h2"), _bullets(sec["five_why"])]
    if sec.get("escape_point"):
        out += [P("Escape point", "h2"), P(sec["escape_point"])]
    return out


def _d5(sec, rep, base):
    return [_actions(sec["actions"])]


def _d6(sec, rep, base):
    out = [P(sec["summary"])] if sec.get("summary") else []
    if sec.get("validation"):
        rows = [["Check", "Target", "Result"]] + [[v["check"], v["target"], v["result"]] for v in sec["validation"]]
        out.append(_table(rows, [CONTENT_W - 7 * cm, 4 * cm, 3 * cm]))
    return out


def _d7(sec, rep, base):
    return [_actions(sec["actions"])]


def _d8(sec, rep, base):
    led = rep["evidence"].get("ledger", {})
    out = [P(sec["summary"])]
    if led:
        ok = led.get("chain_ok")
        col = "#2a9d8f" if ok else "#d62828"
        out.append(Paragraph(
            f"<b>Ledger integrity:</b> <font color='{col}'><b>{'VERIFIED' if ok else 'FAILED'}</b></font> "
            f"- {led.get('rows_checked', '?')} rows hash-chain checked. Head hash: "
            f"<font face='Courier' size='7.5'>{escape(str(led.get('head_hash', '')))}</font>", S["body"]))
    signed_by, signed_at = sec.get("signed_by"), sec.get("signed_at")
    sig = Table([[P("Approved by (name, role)", "smallb"), P("Signature", "smallb"), P("Date", "smallb")],
                 [P(signed_by or ""), "", P(signed_at or "")]],
                colWidths=[CONTENT_W * 0.45, CONTENT_W * 0.35, CONTENT_W * 0.2], rowHeights=[None, 1.4 * cm])
    sig.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, NAVY), ("INNERGRID", (0, 0), (-1, -1), 0.4, RULE),
                             ("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    note = ("Signed." if signed_by else
            "Not signed. This report is a draft and must be reviewed and signed by a person before it is sent to the customer.")
    return out + [Spacer(1, 6), sig, P(note, "cap")]


RENDERERS = {"D1_team": _d1, "D2_problem": _d2, "D3_containment": _d3, "D4_root_cause": _d4,
             "D5_corrective_action": _d5, "D6_implementation_validation": _d6,
             "D7_prevent_recurrence": _d7, "D8_closure": _d8}


def _annex(rep):
    def flagged(c):
        return c["verdict"] == "REJECT" or "OEM" in c["reason"]
    # Customer returns and station rejects first, then suspects in time order.
    cl = sorted(rep["evidence"]["containment_list"], key=lambda c: (not flagged(c), c["ts"]))
    rows = [["#", "Part ID", "Inspected", "Score", "Verdict", "Reason", "Action"]]
    rows += [[str(i), c["part_id"], c["ts"].replace("T", " ")[:16], f"{c['score']:.3f}", c["verdict"],
              c["reason"], c["action"]] for i, c in enumerate(cl, 1)]
    red = {i for i, c in enumerate(cl, 1) if flagged(c)}
    t = _table(rows, [0.9 * cm, 2.1 * cm, 2.8 * cm, 1.3 * cm, 1.6 * cm, 3.6 * cm, CONTENT_W - 12.3 * cm],
               font=7.5, red_rows=red)
    return [_section_header("A", "Annex A - Containment list"), Spacer(1, 6),
            P(f"{len(cl)} parts from lot {rep['evidence'].get('lot_id', '')}, generated from ledger rows. "
              f"The first {len(red)} rows (red) are customer-returned parts and station rejects."), t]


# --- page furniture -----------------------------------------------------------
def _on_page(rep):
    rid, status = rep.get("report_id", ""), rep.get("status", "")

    def draw(c, doc):
        c.saveState()
        c.setFillColor(NAVY)
        c.rect(0, PAGE_H - 1.0 * cm, PAGE_W, 1.0 * cm, fill=1, stroke=0)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 9)
        c.drawString(MARGIN, PAGE_H - 0.65 * cm, "NIRIKSHAK  |  8D Report")
        c.setFont("Helvetica", 9)
        c.drawRightString(PAGE_W - MARGIN, PAGE_H - 0.65 * cm, rid)
        c.setStrokeColor(RULE)
        c.line(MARGIN, 1.4 * cm, PAGE_W - MARGIN, 1.4 * cm)
        c.setFillColor(GREY)
        c.setFont("Helvetica", 7.5)
        c.drawString(MARGIN, 1.0 * cm, status)
        c.drawRightString(PAGE_W - MARGIN, 1.0 * cm, f"Page {doc.page}")
        c.restoreState()
    return draw


def _cover(rep):
    c = rep["complaint"]
    led = rep["evidence"].get("ledger", {})
    out = [P("8D Problem Solving Report", "title"),
           P(f"Complaint {c.get('complaint_id', '')}: “{c.get('text', '')}”", "subtitle")]
    meta = [
        ["Report ID", rep.get("report_id", ""), "Status", rep.get("status", "")],
        ["Customer", c.get("customer", ""), "Complaint received", c.get("ts", "").replace("T", " ")],
        ["Part", c.get("part_name", ""), "Recipe", c.get("recipe", "")],
        ["Lot", f"{c.get('lot_id', '')} ({c.get('lot_size', '?')} parts)", "Generated",
         f"{rep.get('generated_at', '').replace('T', ' ')}"],
        ["Prepared by", rep.get("generated_by", ""), "Ledger chain",
         ("Verified" if led.get("chain_ok") else "NOT verified") + f" ({led.get('rows_checked', '?')} rows)"],
    ]
    t = Table([[Paragraph(escape(str(x)), S["smallb" if j % 2 == 0 else "small"]) for j, x in enumerate(r)] for r in meta],
              colWidths=[2.6 * cm, CONTENT_W / 2 - 2.6 * cm, 3.2 * cm, CONTENT_W / 2 - 3.2 * cm])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, NAVY), ("INNERGRID", (0, 0), (-1, -1), 0.3, RULE),
                           ("BACKGROUND", (0, 0), (0, -1), LIGHT), ("BACKGROUND", (2, 0), (2, -1), LIGHT),
                           ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return out + [t, Spacer(1, 12)]


def render_8d_pdf(report: dict | str | Path, out_path: str | Path, base_dir: str | Path | None = None) -> Path:
    """Render an 8D report (dict or JSON path) to a PDF. Returns the PDF path."""
    if not isinstance(report, dict):
        base_dir = base_dir or Path(report).parent
        report = json.loads(Path(report).read_text())
    validate(report)
    base = Path(base_dir or ".")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    story = _cover(report)
    for key, code, title in SECTIONS:
        sec = report[key]
        body = RENDERERS[key](sec, report, base)
        story += [KeepTogether([_section_header(code, title), Spacer(1, 6), body[0]]) if body
                  else _section_header(code, title)]
        story += body[1:] + _evidence_line(sec.get("evidence")) + _provenance_line(sec.get("written_by"))
        story += [Spacer(1, 12)]
    story += [PageBreak()] + _annex(report)

    doc = SimpleDocTemplate(str(out_path), pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=1.6 * cm, bottomMargin=1.8 * cm,
                            title=f"8D {report.get('report_id', '')}", author="Nirikshak")
    cb = _on_page(report)
    doc.build(story, onFirstPage=cb, onLaterPages=cb)
    return out_path


def check_pdf(pdf_path: str | Path) -> dict:
    """Read the PDF back and report which section headings and images it contains."""
    from pypdf import PdfReader
    reader = PdfReader(str(pdf_path))
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    flat = " ".join(text.split())
    found = {code: f"{code} {title}" in flat for _, code, title in SECTIONS}
    n_images = sum(len(p.images) for p in reader.pages)
    return {"pages": len(reader.pages), "sections": found, "images": n_images,
            "annex": "Annex A - Containment list" in flat}


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "samples" / "lot47_8d.json"
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("outputs") / "8D_lot47.pdf"
    pdf = render_8d_pdf(src, dst)
    res = check_pdf(pdf)
    print(f"wrote {pdf} ({pdf.stat().st_size // 1024} KB, {res['pages']} pages, {res['images']} images)")
    for code, ok in res["sections"].items():
        print(f"  {code}: {'OK' if ok else 'MISSING'}")
    print(f"  Annex A: {'OK' if res['annex'] else 'MISSING'}")
    sys.exit(0 if all(res["sections"].values()) and res["annex"] else 1)
