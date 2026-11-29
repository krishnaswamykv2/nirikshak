"""Quality passport per lot, computed from a supplier's ledger, and its verification.

A passport states, for one lot: parts inspected (and whether every serial 1..N has a ledger row, i.e. 100%
inspection), PASS / REJECT counts, operator-confirmed defects, drift events, 8D status (none / draft /
signed) and the ledger evidence it rests on:

  lot_head_hash      row_hash of the lot's last `parts` row (its place in the hash chain)
  lot_parts_digest   sha256 of the lot's `parts` row_hashes in chain order (covers every part of the lot)
  lot_labels_digest  same over the lot's `labels` rows
  chain_ok           verify_chain() on the whole ledger (both chains) when the passport was made

passport_hash = sha256 of the passport's canonical JSON (without passport_hash), so an edited file is caught.
verify_passport() recomputes the passport from the ledger and compares field by field.
"""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from nirikshak.ledger import verify_chain
from nirikshak.ledger.db import PART_FIELDS, connect
from nirikshak.ledger.hashchain import compute_row_hash

VERSION = 1
DATA_NOTE = ("Simulated supplier: shift replayed from real PatchCore results on MVTec AD screw test images; "
             "sensors, drift scenario and complaint are synthetic.")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(obj: dict) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def passport_hash(p: dict) -> str:
    return _sha(canonical({k: v for k, v in p.items() if k != "passport_hash"}))


def lots(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT lot_id FROM parts GROUP BY lot_id ORDER BY MIN(seq)")]


def eight_d_status(conn: sqlite3.Connection, lot: str) -> dict:
    """none / draft / signed for the lot's 8Ds (signed if any is signed; else draft if any exists)."""
    rows = conn.execute("SELECT r.report_id, r.json, r.signed_by, r.signed_at FROM reports_8d r JOIN complaints c "
                        "USING (complaint_id) WHERE c.lot_id = ? ORDER BY r.report_id", (lot,)).fetchall()
    signed = [r for r in rows if r["signed_by"]]
    if signed:
        r, status = signed[-1], "signed"
    elif rows:
        r, status = rows[-1], "draft"
    else:
        return {"status": "none", "report_ref": None, "signed_by": None, "signed_at": None, "n_reports": 0}
    return {"status": status, "report_ref": json.loads(r["json"]).get("report_id"), "signed_by": r["signed_by"],
            "signed_at": r["signed_at"], "n_reports": len(rows)}


def _serial(part_id: str) -> int | None:
    tail = part_id.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


def build_passport(conn: sqlite3.Connection, supplier: str, lot: str, chain=None) -> dict:
    """The passport of `lot`, from the ledger behind `conn`. `chain` = a verify_chain() result to reuse."""
    parts = [dict(r) for r in conn.execute(
        "SELECT p.seq, p.part_id, p.recipe, p.ts, p.shift, p.verdict, p.row_hash, "
        "(SELECT l.label FROM labels l WHERE l.part_id = p.part_id ORDER BY l.seq DESC LIMIT 1) AS label "
        "FROM parts p WHERE p.lot_id = ? ORDER BY p.seq", (lot,))]
    if not parts:
        raise ValueError(f"Lot {lot} is not in the ledger.")
    label_hashes = [r[0] for r in conn.execute(
        "SELECT l.row_hash FROM labels l JOIN parts p USING (part_id) WHERE p.lot_id = ? ORDER BY l.seq", (lot,))]
    chain = chain or verify_chain(conn)
    head = conn.execute("SELECT row_hash FROM parts ORDER BY seq DESC LIMIT 1").fetchone()[0]
    serials = sorted(s for s in (_serial(p["part_id"]) for p in parts) if s is not None)
    rejects = [p for p in parts if p["verdict"] == "REJECT"]
    alerts = [dict(r) for r in conn.execute(
        "SELECT alert_id, ts, window_start, window_end, leading_signal FROM alerts WHERE lot_id = ? ORDER BY ts",
        (lot,))]
    p = {
        "passport_version": VERSION,
        "supplier": supplier,
        "lot_id": lot,
        "recipe": parts[0]["recipe"],
        "inspection": {
            "parts_inspected": len(parts),
            "serial_first": serials[0] if serials else None,
            "serial_last": serials[-1] if serials else None,
            # 100%: every serial from 1 to the highest one has exactly one ledger row
            "inspected_100pct": bool(serials) and serials == list(range(1, serials[-1] + 1)),
            "first_ts": parts[0]["ts"], "last_ts": parts[-1]["ts"],
            "shifts": sorted({x["shift"] for x in parts}),
        },
        "verdicts": {"pass": len(parts) - len(rejects), "reject": len(rejects)},
        "labels": {"confirmed_defects": sum(x["label"] == "real_defect" for x in rejects),
                   "false_alarms": sum(x["label"] == "false_alarm" for x in rejects),
                   "rejects_not_labelled": sum(x["label"] is None for x in rejects)},
        "drift_events": alerts,
        "eight_d": eight_d_status(conn, lot),
        "ledger": {
            "lot_head_part": parts[-1]["part_id"],
            "lot_head_hash": parts[-1]["row_hash"],
            "lot_parts_digest": _sha("".join(x["row_hash"] for x in parts)),
            "lot_labels_digest": _sha("".join(label_hashes)),
            "n_label_rows": len(label_hashes),
            "ledger_head_hash": head,
            "chain_ok": chain.ok,
            "rows_checked": chain.rows_checked,
        },
        "data_note": DATA_NOTE,
        "issued_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    p["passport_hash"] = passport_hash(p)
    return p


def passport_for(ledger: str | Path, supplier: str, lot: str) -> dict:
    conn = connect(ledger)
    try:
        return build_passport(conn, supplier, lot)
    finally:
        conn.close()


# --- verification ---------------------------------------------------------------------------

@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def _short(h: str | None) -> str:
    return f"{h[:12]}…" if h else "—"


def _rehash_lot(ledger: str | Path, lot: str) -> tuple[list[str], int]:
    """Recompute row_hash of every `parts` row of the lot from its stored fields and prev_hash."""
    cols = ("seq", *PART_FIELDS, "prev_hash", "row_hash")
    conn = connect(ledger)
    try:
        rows = [dict(zip(cols, r)) for r in conn.execute(
            f"SELECT {', '.join(cols)} FROM parts WHERE lot_id = ? ORDER BY seq", (lot,))]
    finally:
        conn.close()
    return [r["part_id"] for r in rows if compute_row_hash(r, r["prev_hash"]) != r["row_hash"]], len(rows)


def verify_passport(p: dict, ledger: str | Path) -> list[Check]:
    """Recompute the passport from the ledger and compare. Every check must pass for the passport to hold."""
    checks = [Check("Passport file intact", passport_hash(p) == p.get("passport_hash"),
                    f"passport_hash {_short(p.get('passport_hash'))} vs recomputed {_short(passport_hash(p))}")]
    try:
        now = passport_for(ledger, p.get("supplier", ""), p.get("lot_id", ""))
    except ValueError as e:
        return checks + [Check("Lot in ledger", False, str(e))]
    lg, ln = p.get("ledger", {}), now["ledger"]
    v_ok = ln["chain_ok"]
    checks.append(Check("Ledger hash chains verify", v_ok,
                        f"verify_chain: {ln['rows_checked']} rows checked, "
                        f"{'intact' if v_ok else 'BROKEN'}"))
    bad, n = _rehash_lot(ledger, p.get("lot_id", ""))
    checks.append(Check("Lot rows re-hashed", not bad,
                        f"{n} part rows recomputed from their fields" + (f"; mismatch at {', '.join(bad[:3])}"
                                                                           if bad else ", all match")))
    for key, name in (("lot_head_hash", "Lot head hash"), ("lot_parts_digest", "Lot parts digest"),
                      ("lot_labels_digest", "Lot labels digest")):
        checks.append(Check(name, lg.get(key) == ln[key], f"passport {_short(lg.get(key))} · ledger now {_short(ln[key])}"))
    for key, name in (("inspection", "Inspection counts"), ("verdicts", "PASS / REJECT counts"),
                      ("labels", "Confirmed defects"), ("drift_events", "Drift events"), ("eight_d", "8D status")):
        same = p.get(key) == now[key]
        if key == "eight_d":
            detail = f"passport {p.get(key, {}).get('status')} · ledger now {now[key]['status']}"
        elif key == "drift_events":
            detail = f"passport {len(p.get(key) or [])} · ledger now {len(now[key])}"
        else:
            detail = "match" if same else f"passport {p.get(key)} · ledger now {now[key]}"
        checks.append(Check(name, same, detail))
    return checks


# --- PDF -------------------------------------------------------------------------------------

def passport_pdf(p: dict) -> bytes:
    """One-page PDF of the passport (reportlab, same palette as the 8D PDF)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    from nirikshak.report.render import GREY, LIGHT, NAVY, RULE, S

    mono = ParagraphStyle("mono", fontName="Courier", fontSize=7.5, leading=9.5)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.6 * cm,
                            bottomMargin=1.6 * cm, title=f"Quality passport {p['lot_id']}")
    P = lambda t, st="body": Paragraph(escape(str(t)), S[st] if isinstance(st, str) else st)
    i, v, lb, e8, lg = p["inspection"], p["verdicts"], p["labels"], p["eight_d"], p["ledger"]

    def table(rows, widths):
        t = Table([[P(a, "smallb"), P(b, "small") if not isinstance(b, Paragraph) else b] for a, b in rows],
                  colWidths=widths)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, RULE), ("BACKGROUND", (0, 0), (0, -1), LIGHT),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t

    e8_txt = e8["status"] + (f" · {e8['report_ref']}" if e8["report_ref"] else "") + (
        f" · signed by {e8['signed_by']} {str(e8['signed_at'])[:16].replace('T', ' ')} UTC" if e8["signed_by"] else "")
    story = [
        P(f"Quality passport · Lot {p['lot_id']}", "title"),
        P(f"{p['supplier']} · recipe {p['recipe']} · issued {p['issued_at'][:19].replace('T', ' ')} UTC", "subtitle"),
        table([
            ("Parts inspected", f"{i['parts_inspected']} (serials {i['serial_first']}-{i['serial_last']})"),
            ("100% inspected", "yes, every serial has a ledger row" if i["inspected_100pct"] else "NO, serial gaps"),
            ("Inspection time", f"{i['first_ts'].replace('T', ' ')} to {i['last_ts'].replace('T', ' ')} · "
                                f"shift {'/'.join(i['shifts'])}"),
            ("PASS / REJECT", f"{v['pass']} / {v['reject']}"),
            ("Confirmed defects", f"{lb['confirmed_defects']} real defect · {lb['false_alarms']} false alarm · "
                                  f"{lb['rejects_not_labelled']} not labelled"),
            ("Drift events", str(len(p["drift_events"]))),
            ("8D status", e8_txt),
        ], [4.2 * cm, 13.2 * cm]),
        Spacer(1, 10),
    ]
    if p["drift_events"]:
        rows = [["Alert", "Time", "Drift window", "Leading signal"]] + [
            [str(a["alert_id"]), a["ts"].replace("T", " "), f"{a['window_start'][11:16]}-{a['window_end'][11:16]}",
             a["leading_signal"]] for a in p["drift_events"]]
        t = Table([[P(c, "smallb" if r == 0 else "small") for c in row] for r, row in enumerate(rows)],
                  colWidths=[2 * cm, 5 * cm, 4 * cm, 6.4 * cm])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, RULE), ("BACKGROUND", (0, 0), (-1, 0), LIGHT)]))
        story += [P("Drift events", "h2"), t, Spacer(1, 10)]
    story += [
        P("Ledger evidence", "h2"),
        table([
            ("Lot head part", lg["lot_head_part"]),
            ("Lot head hash", Paragraph(lg["lot_head_hash"], mono)),
            ("Lot parts digest", Paragraph(lg["lot_parts_digest"], mono)),
            ("Lot labels digest", Paragraph(f"{lg['lot_labels_digest']} ({lg['n_label_rows']} label rows)", mono)),
            ("Ledger head hash", Paragraph(lg["ledger_head_hash"], mono)),
            ("verify_chain", f"{'intact' if lg['chain_ok'] else 'BROKEN'} · {lg['rows_checked']} rows checked"),
            ("Passport hash", Paragraph(p["passport_hash"], mono)),
        ], [4.2 * cm, 13.2 * cm]),
        Spacer(1, 8),
        Paragraph(escape("Verify: recompute the passport from the supplier's ledger (Nirikshak OEM view, Verify "
                         "passport); every hash and count must match. ") + escape(p["data_note"]),
                  ParagraphStyle("note", parent=S["cap"], textColor=GREY)),
    ]
    doc.build(story)
    return buf.getvalue()


# --- supplier row for the OEM table ------------------------------------------------------------

STATUS = {   # quality status pill: (text, pill kind), worst first
    "chain": ("Chain broken", "bad"),
    "alert": ("Drift alert · no 8D", "bad"),
    "gaps": ("Inspection gaps", "warn"),
    "draft": ("8D open", "warn"),
    "closed": ("Drift closed · 8D signed", "info"),
    "clean": ("Clean", "ok"),
}


def supplier_summary(ledger: str | Path, supplier: str) -> dict:
    """One row of the OEM supplier table plus every lot's passport. All values from the ledger."""
    conn = connect(ledger)
    try:
        chain = verify_chain(conn)
        pps = [build_passport(conn, supplier, lot, chain) for lot in lots(conn)]
    finally:
        conn.close()
    open_alerts = sum(len(p["drift_events"]) for p in pps if p["eight_d"]["status"] != "signed")
    no_8d = sum(len(p["drift_events"]) for p in pps if p["eight_d"]["status"] == "none")
    open_8d = sum(p["eight_d"]["status"] == "draft" for p in pps)
    full = all(p["inspection"]["inspected_100pct"] for p in pps)
    if not chain.ok:
        status = "chain"
    elif no_8d:
        status = "alert"
    elif not full:
        status = "gaps"
    elif open_8d:
        status = "draft"
    elif any(p["drift_events"] for p in pps):
        status = "closed"
    else:
        status = "clean"
    return {"supplier": supplier, "ledger": str(ledger), "n_lots": len(pps),
            "parts": sum(p["inspection"]["parts_inspected"] for p in pps), "inspected_100pct": full,
            "chain_ok": chain.ok, "rows_checked": chain.rows_checked, "chain_table": chain.table,
            "chain_bad": chain.bad_part_id, "open_alerts": open_alerts, "open_8d": open_8d,
            "drift_events": sum(len(p["drift_events"]) for p in pps),
            "status": status, "status_text": STATUS[status][0], "status_kind": STATUS[status][1], "lots": pps}
