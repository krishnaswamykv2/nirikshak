"""Nirikshak dashboard.

    streamlit run app.py

All data comes from nirikshak/data_source.py: the Quality Ledger (SQLite), its
alerts table and the drift engine. Set NIRIKSHAK_DB to use another ledger file.
"""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from nirikshak import data_source as ds

st.set_page_config(page_title="Nirikshak", page_icon="🔍", layout="wide")

ENGINE_ERROR = ds.ensure_ledger()
ALL_PARTS = ds.load_parts()
TOTAL = len(ALL_PARTS)
SUMMARY = ds.drift_summary()
ALERTS = ds.load_alerts()

ss = st.session_state
ss.setdefault("cursor", min(120, TOTAL))   # parts replayed so far; start mid-shift so the feed is populated
ss.setdefault("investigation", None)
ss.setdefault("verify", None)

# --- sidebar: shift replay controls -----------------------------------------
with st.sidebar:
    st.header("Shift replay")
    playing = st.toggle("Play", key="playing")
    speed = st.slider("Parts per second", 1, 20, 4)
    b1, b2 = st.columns(2)
    if b1.button("Reset shift"):
        ss.cursor = 1
    if b2.button("Skip to end"):
        ss.cursor = TOTAL
    lots = list(dict.fromkeys(ALL_PARTS["lot_id"]))
    shifts = "/".join(sorted(ALL_PARTS["shift"].unique()))
    st.caption(f"Lots {lots[0]}–{lots[-1]} · {TOTAL} parts · Shift {shifts}" if lots else "Ledger is empty")
    st.caption(f"Ledger: `{ds.db_path()}`")

st.title("Nirikshak — AI Quality Engineer")
st.info(ds.DATA_NOTE, icon="ℹ️")
if ENGINE_ERROR:
    st.error(f"Drift engine did not run: {ENGINE_ERROR}")


def drift_charts(drift: pd.DataFrame) -> tuple[alt.LayerChart, alt.Chart]:
    d = drift.assign(t=pd.to_datetime(drift["ts"]))
    x = alt.X("t:T", title=None, axis=alt.Axis(format="%H:%M"))
    y_top = max(0.8, float(ALL_PARTS["score"].max()) + 0.05)
    pts = alt.Chart(d).mark_circle(size=18).encode(
        x=x, y=alt.Y("score:Q", title="Anomaly score", scale=alt.Scale(domain=[0, y_top])),
        color=alt.Color("verdict:N", scale=alt.Scale(domain=["PASS", "REJECT"], range=["#8d99ae", "#d62828"]),
                        legend=alt.Legend(orient="top-left", title=None)),
        tooltip=["part_id", "ts", "score", "verdict"])
    roll = alt.Chart(d).mark_line(color="#1d3557", strokeWidth=2.5).encode(
        x=x, y="rolling_pass_score:Q", tooltip=[alt.Tooltip("rolling_pass_score:Q", format=".3f")])
    layers = pts + roll + alt.Chart(pd.DataFrame({"y": [ds.THRESHOLD]})).mark_rule(
        color="#d62828", strokeDash=[6, 4]).encode(y="y:Q")
    if SUMMARY["limit"] is not None:
        layers += alt.Chart(pd.DataFrame({"y": [SUMMARY["limit"]]})).mark_rule(
            color="#e76f51", strokeDash=[2, 3]).encode(y="y:Q")
    vib = alt.Chart(d).mark_line(color="#2a9d8f", strokeWidth=2).encode(
        x=alt.X("t:T", title="Time", axis=alt.Axis(format="%H:%M")),
        y=alt.Y("vib_roll:Q", title="Vib RMS (mm/s)", scale=alt.Scale(zero=False)),
        tooltip=["part_id", alt.Tooltip("vib_roll:Q", format=".2f")]).properties(height=130)
    return layers.properties(height=260), vib


def live_section():
    if TOTAL == 0:
        st.warning("The ledger has no parts yet.")
        return
    if ss.playing and ss.cursor < TOTAL:
        ss.cursor = min(TOTAL, ss.cursor + speed)
    st.progress(ss.cursor / TOTAL, text=f"Shift replay: part {ss.cursor} of {TOTAL}")
    parts = ALL_PARTS.iloc[:ss.cursor]
    drift = ds.load_drift(parts)
    n_rej = int((parts["verdict"] == "REJECT").sum())
    now_ts = parts["ts"].iloc[-1]
    raised = ALERTS[ALERTS["ts"] <= now_ts]

    c = st.columns(5)
    c[0].metric("Inspected", len(parts))
    c[1].metric("PASS", len(parts) - n_rej)
    c[2].metric("REJECT", n_rej)
    c[3].metric("Last score", f"{parts['score'].iloc[-1]:.3f}")
    c[4].metric("Drift", "ALERT" if len(raised) else "Normal")
    for a in raised.itertuples():
        st.warning(f"Drift alert #{a.alert_id} at {a.ts[11:16]}, lot {a.lot_id}: window "
                   f"{a.window_start[11:16]}–{a.window_end[11:16]}, leading signal **{a.leading_signal}**.",
                   icon="⚠️")
        with st.expander(f"Alert #{a.alert_id} details"):
            st.write(a.description)

    left, right = st.columns([2, 3])
    with left:
        st.subheader("Verdict feed")
        feed = parts.iloc[::-1].head(25)[["part_id", "ts", "score", "verdict", "operator_label",
                                           "vib_rms", "current_a", "temp_c"]]
        feed = feed.assign(ts=feed["ts"].str[11:19])
        st.dataframe(
            feed.style.map(lambda v: "color:#d62828;font-weight:bold" if v == "REJECT"
                           else "color:#2a9d8f" if v == "PASS" else "", subset=["verdict"]),
            hide_index=True, height=420, width="stretch",
            column_config={"score": st.column_config.NumberColumn(format="%.3f"),
                           "operator_label": st.column_config.TextColumn("label"),
                           "vib_rms": st.column_config.NumberColumn("vib mm/s", format="%.2f"),
                           "current_a": st.column_config.NumberColumn("current A", format="%.2f"),
                           "temp_c": st.column_config.NumberColumn("temp °C", format="%.1f")})
    with right:
        st.subheader("Drift")
        top, vib = drift_charts(drift)
        st.caption("PASS score trend: line = rolling mean, dashed = reject threshold, dotted = drift alert limit")
        st.altair_chart(top, width="stretch", height=280)
        st.caption("Vibration RMS, rolling mean")
        st.altair_chart(vib, width="stretch", height=170)


st.fragment(run_every=1.0 if playing else None)(live_section)()

st.divider()
col_l, col_c = st.columns([1, 2])

with col_l:
    st.subheader("Quality ledger")
    st.caption("Every part and label row is SHA-256 hash-chained to the previous one.")
    if st.button("Verify ledger", type="primary"):
        ss.verify = ds.verify_ledger()
    r = ss.verify
    if r:
        if r.ok:
            st.success(f"Chain intact: {r.rows_checked} rows verified.")
            if r.head_hash:
                st.caption(f"Head hash `{r.head_hash[:16]}…{r.head_hash[-8:]}`")
        else:
            st.error(f"Chain broken in `{r.table}` at {r.first_bad_part} "
                     f"({r.rows_checked} rows verified before it). {r.reason}")

with col_c:
    st.subheader("Customer complaint")
    text = st.text_area("Complaint text", "Lot 47: 3 screws with damaged threads", height=80)
    if st.button("Investigate", type="primary", disabled=not text.strip()):
        with st.spinner("Tracing lot, finding drift window, drafting 8D with the local LLM..."):
            ss.investigation = ds.investigate(text, use_agents=True)

    inv = ss.investigation
    if inv and inv.report is None:
        st.warning(inv.note)
    elif inv:
        rep = inv.report
        st.caption(inv.note)
        ev = rep["evidence"]
        w = ev["drift_window"]
        m = st.columns(3)
        m[0].metric("Drift window", f"{w['start'][11:16]}–{w['end'][11:16]}")
        m[1].metric("Parts to quarantine", sum(c["verdict"] == "PASS" for c in ev["containment_list"]))
        m[2].metric("Leading signal", w["leading_signal"])
        with st.expander("D2 Problem description", expanded=True):
            st.write(rep["D2_problem"]["summary"])
        with st.expander("D4 Root cause"):
            st.write(rep["D4_root_cause"]["statement"])
            st.image(ev["drift_chart_path"])
        with st.expander("D3 Containment list"):
            st.dataframe(pd.DataFrame(ev["containment_list"]), hide_index=True, width="stretch")
        st.download_button("Download 8D report (PDF)", inv.pdf_path.read_bytes(),
                           file_name=inv.pdf_path.name, mime="application/pdf")
        st.caption("Draft only. A person must review and sign before anything goes to the customer.")
