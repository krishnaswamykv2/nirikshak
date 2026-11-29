"""Overview (docs/design/overview.html): alert banner, KPIs, lots, defect types, open complaint, recipe."""
from __future__ import annotations

from html import escape

import streamlit as st

from nirikshak import data_source as ds
from nirikshak.ui import state, theme
from nirikshak.ui.theme import hhmm, kpi, nice, pill

SENSOR_NAME = {"vib_rms": "Vibration", "current_a": "Motor current", "temp_c": "Temperature"}


def fmt_min(m: float) -> str:
    return f"{m:.0f}" if float(m).is_integer() else f"{m:.1f}"


key = state.ledger_key()
P = state.parts(key)
S = state.summary(key)
rec = state.recipe()
ew = state.early_warning()
model, llm_ok = state.llm_status()
v = state.verify()

lots = list(dict.fromkeys(P["lot_id"]))
shifts = "/".join(sorted(P["shift"].unique()))
chain = (pill(f"Ledger chain intact · {v.rows_checked} rows", "ok", icon=theme.ICON_CHECK) if v.ok
         else pill(f"Ledger chain broken at {v.first_bad_part}", "bad"))
agents = (pill("Demo replay · no LLM", "neutral") if state.demo_replay()
          else pill("Agents ready", "info") if llm_ok else pill("Agents: recorded Gemma run", "neutral"))
theme.header(f"Shift {shifts} · {len(lots)} lots · simulated replay", "Quality overview", chain + agents)

# --- amber drift banner ------------------------------------------------------------
if S:
    lead = SENSOR_NAME.get(S["leading_signal"], S["leading_signal"])
    quiet = " and ".join(SENSOR_NAME.get(s, s).lower() for s in S["quiet_sensors"])
    if S["alert_to_reject_min"] is not None:
        gap = S["alert_to_reject_min"]
        rel = (f" — {fmt_min(gap)} min before the first confirmed defect" if gap >= 0
               else f" — {fmt_min(-gap)} min after the first confirmed defect")
    else:
        rel = ""
    onset = (f"{lead} left its baseline at {hhmm(S['onset_ts'])}, {fmt_min(S['onset_to_alert_min'])} min before "
             f"the alert. " if S["onset_ts"] else "")
    with st.container(key="banner"):
        c = st.columns([7, 1.3, 1.6], vertical_alignment="center")
        with c[0]:
            theme.html(f'<div class="nk-banner">{theme.ICON_WARN}<div>'
                       f'<div class="t">Drift alert on Lot {escape(S["lot"])} at {hhmm(S["alert_ts"])}{rel}</div>'
                       f'<div class="d">{escape(onset)}{escape(quiet.capitalize())} stayed normal. '
                       f'{S["n_suspects"]} passed parts in the drift window are suspect.</div></div></div>')
        c[1].page_link("views/drift.py", label="View drift")
        with c[2].container(key="hold"):
            st.page_link("views/complaints.py", label=f"Investigate {S['lot']}")

# --- KPI cards -----------------------------------------------------------------------
cards = [kpi("Parts inspected", f"{len(P)}", f"{len(lots)} lots · {lots[0]} to {lots[-1]}" if lots else "")]
if rec.get("image_auroc") is not None:
    cards.append(kpi("Detection quality", f"{rec['image_auroc']:.3f}", f"Image AUROC · MVTec {rec['recipe']}"))
if S:
    cards.append(kpi(f"Drift window {S['lot']}", f"{S['n_window']}",
                     f"{S['n_rejects']} rejected · {S['n_confirmed']} confirmed real", unit="parts"))
else:
    cards.append(kpi("Drift window", "None", "No drift alert in the ledger"))
if ew:
    ok = ew["alerted_first"] == ew["runs"]
    cards.append(kpi("Early warning", f"{ew['alerted_first']} / {ew['runs']}",
                     "runs alerted before first real defect", color=theme.C["ok"] if ok else theme.C["warn"]))
theme.html(f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px">'
           f'{"".join(cards)}</div>')

# --- lots table + defect types ---------------------------------------------------------
A = state.alerts(key)
left, right = st.columns([2, 1], gap="medium")
with left, st.container(key="card-lots"):
    h = st.columns([3, 1], vertical_alignment="center")
    h[0].html('<div class="lbl">Lots this shift</div>')
    h[1].page_link("views/ledger.py", label="Open ledger")
    rows = []
    for lot in lots:
        lp = P[P["lot_id"] == lot]
        al = A[A["lot_id"] == lot]
        if len(al):
            a = al.iloc[0]
            r = ds.latest_report(lot)
            if r and r["signed_by"]:
                status = pill(f"8D signed · {r['signed_by']}", "ok")
            elif r:
                status = pill("On hold · 8D draft", "warn")
            else:
                status = pill("On hold · no 8D yet", "warn")
            rows.append(f'<tr class="warnrow"><td style="font-weight:600">{lot}</td><td>{escape(lp["recipe"].iloc[0])}'
                        f'</td><td>{hhmm(a["window_start"])} – {hhmm(a["window_end"])}</td>'
                        f'<td style="color:#B25E00;font-weight:600">Alert {hhmm(a["ts"])} · '
                        f'{escape(a["leading_signal"])}</td><td>{status}</td></tr>')
        else:
            n_rej = int((lp["verdict"] == "REJECT").sum())
            rows.append(f'<tr><td style="font-weight:600">{lot}</td><td>{escape(lp["recipe"].iloc[0])}</td>'
                        f'<td class="sec">—</td><td class="sec">None · {n_rej} rejects</td>'
                        f'<td>{pill("Inspected · no alert", "ok")}</td></tr>')
    st.html('<div class="tscroll" style="margin:0 -20px -20px"><table class="nk"><thead><tr><th>Lot</th>'
            '<th>Recipe</th><th>Drift window</th><th>Drift</th><th>Status</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')

with right:
    if S:
        types = dict(S["defect_types"])
        for c in state.defect_classes():
            types.setdefault(c, 0)
        top = max(types.values(), default=0) or 1
        bars = []
        for t, n in types.items():
            muted = ' style="color:#4E5767;font-family:Archivo,sans-serif"' if n == 0 else ""
            bars.append(f'<div><div style="display:flex;justify-content:space-between;font:500 14px \'IBM Plex Sans\','
                        f'sans-serif"{muted}><span>{escape(nice(t))}</span><span style="font-weight:700">{n}</span></div>'
                        f'<div class="bar"><i style="width:{100 * n / top:.0f}%"></i></div></div>')
        theme.html(f'<div class="card" style="display:flex;flex-direction:column;gap:16px">'
                   f'<div class="lbl">Confirmed defect types · {S["lot"]}</div>'
                   f'<div style="display:flex;flex-direction:column;gap:14px">{"".join(bars)}</div>'
                   f'<div class="sec" style="font-size:12px">Operator-confirmed rejects inside the drift window '
                   f'({S["n_confirmed"]} parts). Type = MVTec class of the replayed image.</div></div>')
    else:
        theme.html('<div class="card"><div class="lbl">Confirmed defect types</div>'
                   '<div class="sec" style="margin-top:10px">No drift alert, so no drift window.</div></div>')

# --- open complaint + recipe (same columns: no dead space under the shorter card) ------
with left, st.container(key="card-complaint"):
    r = ds.latest_report(S["lot"] if S else None) or ds.latest_report()
    c = st.columns([4, 1], vertical_alignment="center")
    if r:
        ev = r["report"]["evidence"]
        n_q = sum(x["verdict"] == "PASS" for x in ev["containment_list"])
        pills = ([pill(f"Signed by {r['signed_by']}", "ok"), pill(f"Signed {r['signed_at'][:16].replace('T', ' ')}"
                                                                   " UTC", "neutral")]
                 if r["signed_by"] else [pill("8D draft ready", "info"), pill("Awaiting sign-off", "warn")])
        pills.append(pill(f"{n_q} parts to quarantine", "neutral"))
        c[0].html(f'<div class="lbl">{"Latest complaint" if r["signed_by"] else "Open complaint"} · '
                  f'{escape(r["report"]["report_id"])}</div>'
                  f'<div style="font:600 17px \'IBM Plex Sans\',sans-serif;margin-top:10px">"{escape(r["text"])}"</div>'
                  f'<div class="nk-pills" style="gap:8px;margin-top:12px">{"".join(pills)}</div>')
        label = "Open 8D" if r["signed_by"] else "Review 8D"
    else:
        c[0].html('<div class="lbl">Open complaint</div><div style="font:600 17px \'IBM Plex Sans\',sans-serif;'
                  'margin-top:10px">No complaint recorded yet</div><div class="sec" style="margin-top:6px">'
                  'Paste an OEM complaint to trace the lot and draft an 8D.</div>')
        label = "New complaint"
    with c[1].container(key="cta"):
        st.page_link("views/complaints.py", label=label)

with right:
    extra = (f"Pixel AUROC {rec['pixel_auroc']:.3f} · F1 {rec['f1']:.3f}<br>" if rec.get("pixel_auroc") else "")
    theme.html(f'<div class="card"><div class="lbl">Station recipe</div>'
               f'<div style="font:600 16px \'IBM Plex Sans\',sans-serif;margin-top:10px">{escape(rec["station_recipe"])} · '
               f'{escape(theme.model_name(rec["model"]))}</div><div class="sec" style="line-height:1.7;margin-top:6px">'
               f'Reject threshold {rec["threshold"]:.4f}<br>{extra}Measured on {rec["n_test"]} MVTec AD test images'
               f'</div></div>')

st.caption(ds.DATA_NOTE)
