"""Failure patterns: the OEM knowledge base of signed 8Ds, grouped into patterns in plain Python.

Entries: nirikshak/oem/kb.py (append-only, hash-chained `kb` table). Patterns group entries by
(leading signal, defect type family); counts, suppliers, most common root cause and fix are computed here
from the entries, not by the LLM.
"""
from __future__ import annotations

from html import escape

import streamlit as st

from nirikshak.oem import kb
from nirikshak.ui import state, theme
from nirikshak.ui.theme import kpi, pill

ss = st.session_state
ss.setdefault("kb_verify", None)

state.ensure_suppliers()
E = state.kb_entries(state.kb_key())
PATS = kb.patterns(E)

h = st.columns([5, 1.2], vertical_alignment="bottom")
n_syn = sum(e["synthetic"] for e in E)
h[0].html(f'<div class="lbl">Knowledge base · {len(E)} signed 8Ds · {n_syn} synthetic seeds</div>'
          f'<h1 class="nk-h1">Failure patterns</h1>')
with h[1].container(key="dark"):
    if st.button("Verify KB chain", width="stretch"):
        conn = kb.open_kb()
        try:
            ss.kb_verify = kb.verify_kb(conn)
        finally:
            conn.close()

v = ss.kb_verify
if v is not None:
    if v.ok:
        st.html(f'<div class="card" style="display:flex;align-items:center;gap:12px;background:#F2FBF6;'
                f'border-color:#BFE7D1">{theme.ICON_CHECK}<div style="font:600 14px \'IBM Plex Sans\',sans-serif;'
                f'color:#0B6B44">KB chain intact · {v.rows_checked} entries re-hashed</div></div>')
    else:
        st.html(f'<div class="card" style="background:#FDECEC;border-color:#F5B5B5;font:600 14px \'IBM Plex Sans\','
                f'sans-serif;color:#C92A2A">KB chain broken at {escape(v.bad_part_id or "?")}: '
                f'{escape(v.reason or "")}</div>')

suppliers = sorted({e["supplier"] for e in E if e["supplier"] != kb.ARCHIVE})
multi = sum(p["n_cases"] > 1 for p in PATS)
cards = [
    kpi("Signed 8Ds", f"{len(E)}", f"{n_syn} synthetic seeds · {len(E) - n_syn} signed in the dashboard"),
    kpi("Patterns", f"{len(PATS)}", f"{multi} seen more than once"),
    kpi("Suppliers", f"{len(suppliers)}", "plus the past 8D archive" if any(e["supplier"] == kb.ARCHIVE for e in E)
        else ""),
]
theme.html(f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px">'
           f'{"".join(cards)}</div>')

if not PATS:
    st.info("The knowledge base is empty.")
    state.footer()
    st.stop()

# --- pattern table ------------------------------------------------------------------------------
with st.container(key="card-patterns"):
    st.html('<div class="lbl">Patterns · leading signal + defect type</div>')
    trs = []
    for p in PATS:
        where = ", ".join(s.replace(" (simulated)", "") for s in p["suppliers"]) or "—"
        if p["in_archive"]:
            where += " · archive"
        seen = pill(f"{p['n_cases']} case" + ("s" if p["n_cases"] != 1 else ""),
                    "info" if p["n_cases"] > 1 else "neutral", small=True)
        trs.append(f'<tr><td style="font-family:\'IBM Plex Sans\',sans-serif;font-weight:600;font-size:14px">'
                   f'{escape(p["label"])}</td><td>{seen}</td>'
                   f'<td class="sec">{escape(where)}</td><td>{escape(p["root_cause_category"])} '
                   f'<span class="sec">({p["root_cause_n"]}/{p["n_entries"]})</span></td>'
                   f'<td class="sec" style="max-width:340px">{escape(p["corrective_action"])}</td>'
                   f'<td style="white-space:nowrap">{escape(p["last_date"])}</td></tr>')
    st.html('<div class="tscroll" style="margin:0 -20px"><table class="nk" style="min-width:900px"><thead><tr>'
            '<th>Pattern</th><th>Seen</th><th>Suppliers</th><th>Most common root cause</th><th>Most common fix</th>'
            f'<th>Last seen</th></tr></thead><tbody>{"".join(trs)}</tbody></table></div>')
    labels = [p["label"] for p in PATS]
    ss.setdefault("kb_pattern", labels[0])
    if ss.kb_pattern not in labels:
        ss.kb_pattern = labels[0]
    st.pills("Pattern detail", labels, key="kb_pattern")

P = next((p for p in PATS if p["label"] == ss.kb_pattern), None)
if P:
    with st.container(key="card-pattern-detail"):
        st.html(f'<div class="nk-head"><div><div class="lbl">Pattern</div><div style="font:800 24px Archivo,sans-serif;'
                f'margin-top:6px">{escape(P["label"])}</div><div class="sec" style="margin-top:4px">'
                f'{escape(kb.seen_text(P)[:1].upper() + kb.seen_text(P)[1:])} · first {escape(P["first_date"])} · last '
                f'{escape(P["last_date"])}</div></div><div class="nk-pills">'
                f'{pill("Root cause: " + P["root_cause_category"], "info")}'
                f'{pill(str(P["n_synthetic"]) + " of " + str(P["n_entries"]) + " synthetic", "neutral")}</div></div>')
        trs = []
        for e in P["entries"]:
            src = pill("synthetic seed", "neutral", small=True) if e["synthetic"] else pill("signed here", "ok", small=True)
            trs.append(f'<tr><td>{escape(e["entry_id"])}</td><td style="white-space:nowrap">{escape(e["date"])}</td>'
                       f'<td style="font-family:\'IBM Plex Sans\',sans-serif">{escape(e["supplier"])}</td>'
                       f'<td>{escape(e["lot_id"] or "—")}</td><td>{escape(e["report_ref"])}</td>'
                       f'<td class="sec">{escape(e["defect_types"])}</td><td>{escape(e["root_cause_category"])}</td>'
                       f'<td class="sec" style="max-width:300px">{escape(e["corrective_action"])}</td><td>{src}</td>'
                       f'<td class="hash" title="{e["row_hash"]}">{e["row_hash"][:12]}…</td></tr>')
        st.html('<div class="tscroll" style="margin:0 -20px"><table class="nk" style="min-width:1100px"><thead><tr>'
                '<th>Entry</th><th>Date</th><th>Supplier</th><th>Lot</th><th>8D</th><th>Defect types</th>'
                '<th>Root cause</th><th>Corrective action</th><th>Source</th><th>Row hash</th></tr></thead>'
                f'<tbody>{"".join(trs)}</tbody></table></div>')

fam = "; ".join(f"{f} = {', '.join(ts)}" for f, ts in kb.FAMILIES.items())
st.caption(f"Pattern matching is plain Python: entries are grouped by leading signal and defect type family "
           f"({fam}; past-8D defect text is mapped by keyword). A case is one supplier + lot. The KB is "
           f"append-only and hash-chained like the ledger. All seeds are synthetic: the four past 8Ds are fictional "
           f"and the supplier 8Ds were drafted from simulated shifts and signed by \"Demo QE (simulated)\".")
