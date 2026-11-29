"""Drift & sensors: rolling PASS score with vibration overlaid, event markers, raw sensor panels.

Whole ledger (the full shift). Every number comes from the drift engine on the ledger and from
the alerts table.
"""
from __future__ import annotations

from html import escape

import streamlit as st

from nirikshak import data_source as ds
from nirikshak.ui import charts, state, theme
from nirikshak.ui.theme import hhmm, kpi, pill

key = state.ledger_key()
P = state.parts(key)
S = state.summary(key)
D = state.drift_summary(key)
A = state.alerts(key)
BASE = state.sensor_baselines(key)
rec = state.recipe()

right = ""
if D["baseline_mean"] is not None:
    right += pill(f"Baseline {D['baseline_mean']:.3f} ± {D['baseline_sd']:.3f} · alert limit {D['limit']:.3f}", "neutral")
right += (pill(f"{len(A)} drift alert{'s' if len(A) != 1 else ''}", "warn") if len(A)
          else pill("No drift alert", "ok"))
theme.header(f"Drift engine · rolling mean of {ds.engine.DriftConfig().window} PASS scores · whole shift",
             "Drift & sensors", right)

if len(P) == 0 or D["baseline_mean"] is None:
    st.warning("Not enough PASS parts in the ledger for a drift baseline.")
    state.footer()
    st.stop()


def fmt_min(m):
    return "—" if m is None else (f"{m:.0f}" if float(m).is_integer() else f"{m:.1f}")


events = []
if S:
    if S["onset_ts"]:
        events.append({"ts": S["onset_ts"], "label": f"{hhmm(S['onset_ts'])} {S['leading_signal']} onset",
                       "kind": "onset"})
    events.append({"ts": S["alert_ts"], "label": f"{hhmm(S['alert_ts'])} drift alert", "kind": "alert"})
    if S["first_reject_ts"]:
        events.append({"ts": S["first_reject_ts"], "label": f"{hhmm(S['first_reject_ts'])} first real defect",
                       "kind": "reject"})
    gap = S["alert_to_reject_min"]
    cards = [
        kpi(f"{S['leading_signal']} onset", hhmm(S["onset_ts"]),
            f"{S['onset_part']} · {fmt_min(S['onset_to_alert_min'])} min before the alert" if S["onset_ts"]
            else "No sensor changed first", color=charts.MARK["onset"]),
        kpi(f"Drift alert #{S['alert_id']}", hhmm(S["alert_ts"]),
            f"{S['alert_part']} · rolling PASS score > {S['drift_limit']:.3f}", color=charts.MARK["alert"]),
        kpi("First confirmed defect", hhmm(S["first_reject_ts"]),
            (f"{S['first_reject_part']} · {fmt_min(abs(gap))} min {'after' if gap >= 0 else 'before'} the alert")
            if S["first_reject_ts"] else "No real_defect label in the window", color=charts.MARK["reject"]),
        kpi("Leading signal", S["leading_signal"],
            (f"r = {S['corr']:.2f} with score in window · " if S["corr"] is not None else "")
            + f"{', '.join(S['quiet_sensors'])}: no change"),
    ]
    theme.html(f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px">'
               f'{"".join(cards)}</div>')

drift = ds.load_drift(P)
with st.container(key="card-overlay"):
    theme.html('<div class="card-row" style="padding:0 0 4px"><div class="lbl">Rolling PASS score with vibration '
               'overlaid · change from baseline</div></div>')
    st.altair_chart(charts.overlay(drift, (D["baseline_mean"], D["baseline_sd"]), BASE["vib_rms"], events,
                                   height=280), width="stretch")
    mu_v, sd_v = BASE["vib_rms"]
    st.caption(f"Both lines are rolling means of 20 parts, in standard deviations (σ) from their own baseline: "
               f"PASS score {D['baseline_mean']:.3f} ± {D['baseline_sd']:.3f}, vibration {mu_v:.2f} ± {sd_v:.2f} "
               f"mm/s (first {ds.engine.DriftConfig().baseline_n} parts). One axis, two measures. Hover for raw "
               f"values; raw units are in the panels below.")

with st.container(key="card-raw"):
    theme.html('<div class="lbl">Raw values · anomaly score and machine sensors</div>')
    st.altair_chart(charts.score_panel(drift, rec["threshold"], D["limit"], events, height=230), width="stretch")
    cols = st.columns(3)
    for c, s in zip(cols, ds.engine.SENSORS):
        mu, sd = BASE[s]
        tag = " · leading" if S and s == S["leading_signal"] else ""
        c.html(f'<div class="lbl" style="margin-top:6px">{escape(charts.SENSOR_LABEL[s])}{tag}</div>'
               f'<div class="sec" style="font-size:12px">baseline {mu:.2f} ± {sd:.2f}</div>')
        c.altair_chart(charts.sensor_panel(P, s, events, height=150), width="stretch")

if len(A):
    rows = "".join(
        f'<tr><td style="font-weight:600">#{a.alert_id}</td><td>{escape(a.lot_id)}</td><td>{hhmm(a.ts)}</td>'
        f'<td>{hhmm(a.window_start)} – {hhmm(a.window_end)}</td><td>{escape(a.leading_signal or "—")}</td>'
        f'<td class="sec" style="font-size:13px;line-height:1.5">{escape(a.description)}</td></tr>'
        for a in A.itertuples())
    theme.html(f'<div class="card flush"><div class="card-row"><div class="lbl">Alerts table · written by the drift '
               f'engine</div></div><div class="tscroll"><table class="nk"><thead><tr><th>Alert</th><th>Lot</th>'
               f'<th>Raised</th><th>Window</th><th>Leading</th><th>Engine description</th></tr></thead>'
               f'<tbody>{rows}</tbody></table></div></div>')
