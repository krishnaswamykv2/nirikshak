"""OEM view: the four simulated suppliers, their lots and quality passports.

Every supplier has its own ledger file and hash chain (nirikshak/oem/suppliers.py). Each row and passport is
computed from that ledger (nirikshak/oem/passport.py); Verify passport recomputes the hashes from the ledger.
"""
from __future__ import annotations

import json
from html import escape

import streamlit as st

from nirikshak.oem import passport as pp
from nirikshak.oem import suppliers as sup
from nirikshak.ui import state, theme
from nirikshak.ui.theme import hhmm, kpi, pill

ss = st.session_state
ss.setdefault("passports", {})       # "<supplier key>:<lot>" -> passport as issued (shown / exported) here
ss.setdefault("pp_verify", {})       # same key -> list of verify checks

state.ensure_suppliers()
rows = state.supplier_rows(state.oem_key())
by_name = {r["supplier"]: r for r in rows}

n_ok = sum(r["chain_ok"] for r in rows)
right = (pill(f"{n_ok} of {len(rows)} ledger chains intact", "ok" if n_ok == len(rows) else "bad",
              icon=theme.ICON_CHECK if n_ok == len(rows) else "")
         + pill("Simulated suppliers", "neutral"))
theme.header(f"OEM portal · {len(rows)} suppliers · read from each supplier's own ledger", "Supplier quality", right)

# --- KPIs ------------------------------------------------------------------------------------
n_lots = sum(r["n_lots"] for r in rows)
n_parts = sum(r["parts"] for r in rows)
n_full = sum(r["inspected_100pct"] for r in rows)
open_alerts = sum(r["open_alerts"] for r in rows)
open_8d = sum(r["open_8d"] for r in rows)
events = sum(r["drift_events"] for r in rows)
cards = [
    kpi("Suppliers", f"{len(rows)}", "Demo suppliers A–D, all simulated"),
    kpi("Parts inspected", f"{n_parts}", f"{n_lots} lots · 100% inspected at {n_full} of {len(rows)} suppliers"),
    kpi("Drift events", f"{events}", f"{events - open_alerts} closed with a signed 8D"),
    kpi("Open drift alerts", f"{open_alerts}", f"{open_8d} open 8D draft{'s' if open_8d != 1 else ''}",
        color=theme.C["warn"] if open_alerts else theme.C["ok"]),
]
theme.html(f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px">'
           f'{"".join(cards)}</div>')

# --- supplier table -----------------------------------------------------------------------------
with st.container(key="card-suppliers"):
    st.html('<div class="lbl">Suppliers</div>')
    trs = []
    for r in rows:
        chain = (pill(f"Intact · {r['rows_checked']} rows", "ok", small=True) if r["chain_ok"]
                 else pill(f"Broken at {r['chain_bad']}", "bad", small=True))
        full = pill("Yes", "ok", small=True) if r["inspected_100pct"] else pill("No", "warn", small=True)
        cls = ' class="badrow"' if r["status_kind"] == "bad" else (' class="warnrow"' if r["status_kind"] == "warn" else "")
        trs.append(f'<tr{cls}><td style="font-family:\'IBM Plex Sans\',sans-serif;font-weight:600;font-size:14px">'
                   f'{escape(r["supplier"])}<div class="sec" style="font-weight:400;font-size:12px">'
                   f'{escape(r["scenario"])}</div></td><td>{r["n_lots"]}</td><td>{full}</td><td>{chain}</td>'
                   f'<td>{r["open_alerts"]}</td><td>{r["open_8d"]}</td>'
                   f'<td>{pill(r["status_text"], r["status_kind"], dot=True)}</td></tr>')
    st.html('<div class="tscroll" style="margin:0 -20px"><table class="nk" style="min-width:820px"><thead><tr>'
            '<th>Supplier</th><th>Lots</th><th>100% inspected</th><th>Chain</th><th>Open drift alerts</th>'
            f'<th>Open 8Ds</th><th>Quality status</th></tr></thead><tbody>{"".join(trs)}</tbody></table></div>')
    names = [r["supplier"] for r in rows]
    ss.setdefault("oem_supplier", names[0])
    st.pills("Open supplier", names, key="oem_supplier")

R = by_name.get(ss.oem_supplier)
if R is None:
    st.caption("Pick a supplier above to see its lots and passports.")
    state.footer()
    st.stop()

# --- lots of the supplier ---------------------------------------------------------------------------
EIGHT_D = {"signed": "ok", "draft": "warn", "none": "neutral"}
with st.container(key="card-lots-oem"):
    st.html(f'<div class="lbl">{escape(R["supplier"])} · lots</div>')
    trs = []
    for p in R["lots"]:
        i, v, e8 = p["inspection"], p["verdicts"], p["eight_d"]
        drift = (", ".join(f"{hhmm(a['ts'])} · {escape(a['leading_signal'])}" for a in p["drift_events"])
                 or '<span class="sec">None</span>')
        cls = ' class="warnrow"' if p["drift_events"] and e8["status"] != "signed" else ""
        trs.append(f'<tr{cls}><td style="font-weight:600">{escape(p["lot_id"])}</td><td>{i["parts_inspected"]}</td>'
                   f'<td>{"Yes" if i["inspected_100pct"] else "No"}</td><td>{v["pass"]} / {v["reject"]}</td>'
                   f'<td>{p["labels"]["confirmed_defects"]}</td><td>{drift}</td>'
                   f'<td>{pill(e8["status"], EIGHT_D[e8["status"]], small=True)}</td>'
                   f'<td class="hash" title="{p["ledger"]["lot_head_hash"]}">{p["ledger"]["lot_head_hash"][:12]}…</td></tr>')
    st.html('<div class="tscroll" style="margin:0 -20px"><table class="nk" style="min-width:820px"><thead><tr>'
            '<th>Lot</th><th>Parts</th><th>100%</th><th>Pass / reject</th><th>Confirmed defects</th>'
            f'<th>Drift events</th><th>8D</th><th>Lot head hash</th></tr></thead><tbody>{"".join(trs)}</tbody>'
            '</table></div>')
    lot_ids = [p["lot_id"] for p in R["lots"]]
    lot_key = f"oem_lot_{R['key']}"
    ss.setdefault(lot_key, next((p["lot_id"] for p in R["lots"] if p["drift_events"]), lot_ids[0]))
    st.pills("Passport for lot", lot_ids, key=lot_key)

lot = ss.get(lot_key)
if not lot:
    state.footer()
    st.stop()

# --- passport ----------------------------------------------------------------------------------------
pkey = f"{R['key']}:{lot}"
fresh = next(p for p in R["lots"] if p["lot_id"] == lot)
P = ss.passports.get(pkey)
if P is None or P["ledger"]["ledger_head_hash"] != fresh["ledger"]["ledger_head_hash"]:
    P = ss.passports[pkey] = fresh       # the passport as issued here = what Export downloads
i, v, lb, e8, lg = P["inspection"], P["verdicts"], P["labels"], P["eight_d"], P["ledger"]

left, right = st.columns([3, 2], gap="medium")
with left, st.container(key="card-passport"):
    e8_line = e8["status"].capitalize() + (f" · {e8['report_ref']}" if e8["report_ref"] else "") + (
        f" · signed by {e8['signed_by']}" if e8["signed_by"] else "")
    facts = [
        ("Parts inspected", f"{i['parts_inspected']}", f"serials {i['serial_first']}–{i['serial_last']} · "
                                                       + ("100% inspected" if i["inspected_100pct"] else "serial gaps")),
        ("Pass / reject", f"{v['pass']} / {v['reject']}", f"shift {'/'.join(i['shifts'])} · {hhmm(i['first_ts'])}–"
                                                         f"{hhmm(i['last_ts'])}"),
        ("Confirmed defects", f"{lb['confirmed_defects']}", f"{lb['false_alarms']} false alarms by operator"),
        ("Drift events", f"{len(P['drift_events'])}",
         ", ".join(f"{hhmm(a['ts'])} {a['leading_signal']}" for a in P["drift_events"]) or "None"),
    ]
    tiles = "".join(f'<div style="padding:14px;border-radius:10px;background:#F8F9FB;border:1px solid #EEF1F5">'
                    f'<div class="lbl">{escape(a)}</div><div style="font:700 26px Archivo,sans-serif;margin-top:8px">'
                    f'{escape(b)}</div><div class="sec" style="font-size:12px;margin-top:4px">{escape(c)}</div></div>'
                    for a, b, c in facts)
    st.html(f'<div class="nk-head"><div><div class="lbl">Quality passport</div><div style="font:800 24px Archivo,'
            f'sans-serif;margin-top:6px">Lot {escape(lot)} · {escape(R["supplier"])}</div></div>'
            f'<div class="nk-pills">{pill("8D " + e8_line, EIGHT_D[e8["status"]])}'
            f'{pill("Chain intact" if lg["chain_ok"] else "Chain BROKEN", "ok" if lg["chain_ok"] else "bad")}</div></div>'
            f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;'
            f'margin-top:16px">{tiles}</div>')
    hashes = [("Lot head", f"{lg['lot_head_hash']} ({lg['lot_head_part']})"), ("Lot parts digest", lg["lot_parts_digest"]),
              ("Lot labels digest", f"{lg['lot_labels_digest']} ({lg['n_label_rows']} label rows)"),
              ("Ledger head", lg["ledger_head_hash"]), ("Passport hash", P["passport_hash"])]
    st.html('<div style="margin-top:4px">' + "".join(
        f'<div style="display:flex;gap:12px;padding:7px 0;border-bottom:1px solid #EEF1F5"><span class="lbl" '
        f'style="flex:0 0 140px;padding-top:2px">{escape(a)}</span><span class="mono" style="font-size:12px;'
        f'color:#3A4254;word-break:break-all">{escape(b)}</span></div>' for a, b in hashes)
        + f'<div class="sec" style="font-size:12px;margin-top:8px">verify_chain at issue: '
          f'{"intact" if lg["chain_ok"] else "BROKEN"}, {lg["rows_checked"]} rows · issued '
          f'{escape(P["issued_at"][:16].replace("T", " "))} UTC · {escape(P["data_note"])}</div></div>')

with right, st.container(key="card-pp-actions"):
    st.html('<div class="lbl">Export and verify</div><p class="sec" style="margin:8px 0 0">The OEM gets the passport '
            'as JSON and PDF. Verify recomputes it from the supplier\'s ledger: every part row of the lot is re-hashed, '
            'both hash chains are checked, and each count and digest must match.</p>')
    c = st.columns(2)
    fname = f"passport_{R['key']}_{lot}"
    c[0].download_button("Export JSON", json.dumps(P, indent=2), file_name=f"{fname}.json",
                         mime="application/json", width="stretch", key="pp_json")
    c[1].download_button("Export PDF", state.passport_pdf(P["passport_hash"], P), file_name=f"{fname}.pdf",
                         mime="application/pdf", width="stretch", key="pp_pdf")
    with st.container(key="dark"):
        if st.button("Verify passport", width="stretch", key="pp_verify_btn"):
            ss.pp_verify[pkey] = pp.verify_passport(P, sup.ledger_path(R["key"]))
    up = st.file_uploader("Or verify a passport file (JSON)", type=["json"], key=f"pp_upload_{pkey}")
    checks, what = ss.pp_verify.get(pkey), f"Lot {lot} passport"
    if up is not None:
        try:
            got = json.loads(up.getvalue().decode("utf-8"))
            src = next((s for s in sup.SUPPLIERS if s.name == got.get("supplier")), None)
            if src is None:
                st.error(f"Unknown supplier in the file: {got.get('supplier')!r}")
                checks = None
            else:
                checks, what = pp.verify_passport(got, sup.ledger_path(src)), f"File {up.name}"
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError) as e:
            st.error(f"Not a passport JSON file: {e}")
            checks = None
    if checks:
        ok = all(c.ok for c in checks)
        items = "".join(f'<div style="display:flex;gap:8px;align-items:flex-start;padding:6px 0;border-bottom:1px solid '
                        f'#EEF1F5">{pill("ok" if c.ok else "fail", "ok" if c.ok else "bad", small=True)}<div><div '
                        f'style="font:600 13px \'IBM Plex Sans\',sans-serif">{escape(c.name)}</div><div class="sec" '
                        f'style="font-size:12px">{escape(c.detail)}</div></div></div>' for c in checks)
        head = (f'<div style="padding:10px 12px;border-radius:8px;background:{"#E6F7EF" if ok else "#FDECEC"};'
                f'font:700 14px \'IBM Plex Sans\',sans-serif;color:{"#0B6B44" if ok else "#C92A2A"}">'
                f'{escape(what)}: {"verified, matches the ledger" if ok else "does NOT match the ledger"} '
                f'({sum(c.ok for c in checks)}/{len(checks)} checks)</div>')
        st.html(head + f'<div style="margin-top:6px">{items}</div>')

st.caption("Demo suppliers A–D are simulated: each is a run of the shift simulator with its own seed and drift "
           "scenario, in its own ledger file, replaying real PatchCore results on MVTec AD screw images. Sensor "
           "readings, drift scenarios, complaints and the seeded 8D sign-offs are synthetic.")
