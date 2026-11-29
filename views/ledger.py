"""Evidence ledger (docs/design/ledger.html): verify_chain, tamper demo on a copy, parts per lot.

The tamper demo copies the ledger to a temp file (sqlite backup API, read-only on the real file),
edits one score there and runs verify_chain on the copy. The real ledger is never written.
"""
from __future__ import annotations

from html import escape

import streamlit as st

from nirikshak import data_source as ds
from nirikshak.ui import state, theme
from nirikshak.ui.theme import hhmm, pill

SIGMA = 3.0
ss = st.session_state
ss.setdefault("verify", None)
ss.setdefault("tamper", None)

key = state.ledger_key()
P = state.parts(key)
L = state.labels(key)
S = state.summary(key)
BASE = state.sensor_baselines(key)

h = st.columns([5, 1.2], vertical_alignment="bottom")
h[0].html('<div class="lbl">Tamper-evident record of every part</div><h1 class="nk-h1">Evidence ledger</h1>')
with h[1].container(key="dark"):
    if st.button("Verify chain", width="stretch"):
        ss.verify = ds.verify_ledger()

if len(P) == 0:
    st.warning("The ledger has no parts yet.")
    state.footer()
    st.stop()

# --- chain status + tamper demo -------------------------------------------------------
left, right = st.columns([2, 1], gap="medium")
v = ss.verify
with left:
    if v is None:
        theme.html(f'<div class="card" style="display:flex;align-items:center;gap:22px;min-height:120px">'
                   f'<div><div style="font:700 24px Archivo,sans-serif">Not verified yet</div>'
                   f'<div class="sec" style="font-size:14px;margin-top:4px">{len(P)} parts + {len(L)} operator labels '
                   f'in two hash chains. Verify chain recomputes every SHA-256 from the stored fields.</div></div></div>')
    elif v.ok:
        head = f" Head hash {v.head_hash[:16]}…{v.head_hash[-8:]}." if v.head_hash else ""
        theme.html(f'<div class="card" style="display:flex;flex-wrap:wrap;align-items:center;gap:22px;'
                   f'background:#F2FBF6;border-color:#BFE7D1"><div style="width:64px;height:64px;border-radius:50%;'
                   f'background:#12A26B;display:flex;align-items:center;justify-content:center">{theme.ICON_OK_BIG}</div>'
                   f'<div style="flex:1 1 300px"><div style="font:700 24px Archivo,sans-serif;color:#0B6B44">'
                   f'Chain intact</div><div style="font:14px/1.6 Archivo,sans-serif;color:#1F5A3F;margin-top:4px">'
                   f'{v.rows_checked} rows checked · {len(P)} parts + {len(L)} operator labels. Every row\'s SHA-256 '
                   f'includes the previous row\'s hash, so any edit or deletion breaks the chain from that row on.'
                   f'<span class="mono" style="font-size:12px">{escape(head)}</span></div></div></div>')
    else:
        theme.html(f'<div class="card" style="display:flex;flex-wrap:wrap;align-items:center;gap:22px;'
                   f'background:#FDECEC;border-color:#F5B5B5"><div style="width:64px;height:64px;border-radius:50%;'
                   f'background:#E03131;display:flex;align-items:center;justify-content:center">{theme.ICON_BAD_BIG}</div>'
                   f'<div style="flex:1 1 300px"><div style="font:700 24px Archivo,sans-serif;color:#C92A2A">'
                   f'Chain broken in {escape(v.table or "?")} at {escape(v.first_bad_part or "?")}</div>'
                   f'<div style="font:14px/1.6 Archivo,sans-serif;color:#8F1D1D;margin-top:4px">{v.rows_checked} rows '
                   f'verified before it. {escape(v.reason or "")}</div></div></div>')

target = (S["first_reject_part"] if S and S["first_reject_part"] else P["part_id"].iloc[len(P) // 2])
with right, st.container(key="card-tamper"):
    st.html('<div class="lbl" style="color:#8F1D1D">Tamper demo</div><p class="sec" style="margin:8px 0 0">Changes '
            'one score on a copy of the ledger, then re-verifies the copy. The check names the exact row that was '
            'edited. The real ledger is only read.</p>')
    with st.container(key="tamper"):
        if st.button(f"Edit {target} on a copy", width="stretch"):
            ss.tamper = ds.tamper_demo(target)
            ss.tamper_real_ok = ds.verify_ledger().ok
    t = ss.tamper
    if t:
        r = t.result
        res = (f"Result: chain broken at {escape(r.table)} row {escape(r.first_bad_part)}" if not r.ok
               else "Result: chain still verifies (unexpected)")
        st.html(f'<div style="padding:10px 12px;border-radius:8px;background:#FDECEC;font:600 13px Archivo,sans-serif;'
                f'color:#8F1D1D">{res}</div><div class="sec" style="font-size:12px;margin-top:8px">Score on the copy '
                f'{t.old_score:.4f} → {t.new_score:.4f}. Real ledger re-verified after the demo: '
                f'{"intact" if ss.tamper_real_ok else "BROKEN"}.</div>')

# --- parts table ---------------------------------------------------------------------
lots = list(dict.fromkeys(P["lot_id"]))
ss.setdefault("ledger_lot", S["lot"] if S else lots[-1])
ss.setdefault("ledger_filter", "All")
with st.container(key="card-parts"):
    c = st.columns([2, 3, 3], vertical_alignment="center")
    c[0].html(f'<div class="lbl">Parts · Lot {escape(ss.ledger_lot)}</div>')
    c[1].pills("Lot", lots, key="ledger_lot", label_visibility="collapsed")
    c[2].pills("Filter", ["All", "Rejects", "Drift window"], key="ledger_filter", label_visibility="collapsed")
    lot = ss.ledger_lot or lots[-1]
    rows = P[P["lot_id"] == lot]
    alert = state.alerts(key)
    alert = alert[alert["lot_id"] == lot]
    f = ss.ledger_filter or "All"
    if f == "Rejects":
        rows = rows[rows["verdict"] == "REJECT"]
    elif f == "Drift window":
        rows = (rows[(rows["ts"] >= alert["window_start"].iloc[0]) & (rows["ts"] <= alert["window_end"].iloc[0])]
                if len(alert) else rows.iloc[0:0])
    mu, sd = BASE["vib_rms"]
    onset = S["onset_part"] if S else None
    out = []
    for r in rows.itertuples():
        verdict = pill(r.verdict, "ok" if r.verdict == "PASS" else "bad")
        label = {"real_defect": pill("real defect", "badlbl"), "false_alarm": pill("false alarm", "neutral")}.get(
            r.operator_label, '<span class="sec">—</span>')
        if r.part_id == onset:
            vib = '<span style="color:#B25E00;font-weight:600">onset</span>'
        elif (r.vib_rms - mu) / sd > SIGMA:
            vib = f'high <span class="mono" style="font-size:12px;color:#4E5767">{r.vib_rms:.2f}</span>'
        else:
            vib = f'<span class="sec">normal {r.vib_rms:.2f}</span>'
        cls = ' class="badrow"' if r.operator_label == "real_defect" else ""
        out.append(f'<tr{cls}><td style="font-weight:600">{escape(r.part_id)}</td><td>{r.ts[11:19]}</td>'
                   f'<td>{r.score:.4f}</td><td>{verdict}</td><td>{label}</td><td>{vib}</td>'
                   f'<td class="hash" title="{r.image_sha256}">{r.image_sha256[:12]}…</td>'
                   f'<td class="hash" title="{r.row_hash}">{r.row_hash[:12]}…</td></tr>')
    if not out:
        out = ['<tr><td colspan="8" class="sec">No parts match this filter.</td></tr>']
    win = (f" · drift window {hhmm(alert['window_start'].iloc[0])} – {hhmm(alert['window_end'].iloc[0])}"
           if len(alert) else "")
    st.html(f'<div class="tscroll" style="margin:0 -20px;max-height:560px;overflow-y:auto"><table class="nk" '
            f'style="min-width:900px"><thead><tr><th>Part</th><th>Time</th><th>Score</th><th>Verdict</th><th>Label</th>'
            f'<th>Vibration</th><th>Image hash</th><th>Row hash</th></tr></thead><tbody>{"".join(out)}</tbody></table>'
            f'</div><div class="sec" style="font-size:12px;margin-top:10px">{len(rows)} rows{win}. Rows are '
            f'append-only. Operator labels live in their own hash-chained table, so a later label never changes a '
            f"part's record. Vibration \"high\" = more than {SIGMA:.0f} σ above the baseline {mu:.2f} mm/s.</div>")
