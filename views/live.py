"""Live inspection (docs/design/live.html): replay of the shift from the ledger, part by part.

Play/Pause advances a cursor through the ledger rows in chain order; everything on the page is
"as of" the current part (alerts raised by then, operator labels written by then).
"""
from __future__ import annotations

from html import escape

import pandas as pd
import streamlit as st

from nirikshak import data_source as ds
from nirikshak.ui import charts, state, theme
from nirikshak.ui.theme import hhmm, nice, pill

SPEEDS = [1, 2, 5, 10, 20]
SENSORS = [("vib_rms", "Vibration RMS", "mm/s"), ("current_a", "Motor current", "A"), ("temp_c", "Temperature", "°C")]
SIGMA = 3.0     # |value - baseline mean| > 3 sd -> outside baseline

key = state.ledger_key()
P = state.parts(key)
TOTAL = len(P)
A = state.alerts(key)
S = state.summary(key)
L = state.labels(key)
IMG = state.image_paths(key)
BASE = state.sensor_baselines(key)
rec = state.recipe()
ss = st.session_state
state.replay_state(TOTAL)

if TOTAL == 0:
    st.warning("The ledger has no parts yet.")
    state.footer()
    st.stop()


# --- header + replay controls -------------------------------------------------------
def _toggle():
    ss.playing = not ss.playing
    if ss.playing and ss.cursor >= TOTAL:
        ss.cursor = 1


def _reset():
    ss.cursor, ss.playing = 1, False


def _end():
    ss.cursor, ss.playing = TOTAL, False


h = st.columns([3.6, 1.5, 1.3, 1, 1.25, 1.25], vertical_alignment="bottom")
now_part = P.iloc[min(ss.cursor, TOTAL) - 1]
h[0].html(f'<div class="lbl">Station · {escape(rec["station_recipe"])} · Shift {escape(now_part["shift"])} · '
          f'simulated replay</div><h1 class="nk-h1">Live inspection</h1>')
status = (pill(f"Running · {ss.speed} parts/s", "ok", dot=True) if ss.playing
          else pill("Shift complete", "neutral") if ss.cursor >= TOTAL else pill("Paused", "neutral", dot=True))
h[1].html(f'<div style="display:flex;justify-content:flex-end;padding-bottom:10px">{status}</div>')
h[2].selectbox("Speed", SPEEDS, key="speed", format_func=lambda s: f"{s} parts/s")
h[3].button("Pause" if ss.playing else "Play", on_click=_toggle, width="stretch",
            type="secondary" if ss.playing else "primary")
with h[4].container(key="dark"):
    st.button("Reset shift", on_click=_reset, width="stretch")
h[5].button("Skip to end", on_click=_end, width="stretch")


def as_of(now_ts: str) -> pd.Series:
    """Each part's operator label as written by `now_ts` (labels arrive after the part)."""
    known = L[L["ts"] <= now_ts]
    return known.groupby("part_id")["label"].last()


def thumb_html(row, view: str, current: bool) -> str:
    path = row["heatmap_path"] if view == "Heatmap overlay" else IMG.get(row["part_id"])
    uri = state.thumb(path, 160) if path else None
    edge = "#12A26B" if row["verdict"] == "PASS" else "#E03131"
    ring = "outline:2px solid #3B3FD8;outline-offset:1px;" if current else ""
    inner = (f'<img src="{uri}" alt="" style="width:100%;height:58px;object-fit:cover;display:block">' if uri
             else '<div style="height:58px"></div>')
    return (f'<div title="{row["part_id"]} · {row["verdict"]} · {row["score"]:.3f}" style="border-radius:6px;'
            f'overflow:hidden;background:#1A1F2B;border-bottom:4px solid {edge};{ring}">{inner}'
            f'<div class="mono" style="font-size:10px;color:#AEB6C8;background:#1A1F2B;padding:2px 4px">'
            f'{row["part_id"][-4:]}</div></div>')


def machine_html(row) -> str:
    lines = []
    for s, name, unit in SENSORS:
        mu, sd = BASE[s]
        z = (row[s] - mu) / sd if sd else 0.0
        if z > SIGMA:
            st_txt, col = "above baseline", "#B25E00"
        elif z < -SIGMA:
            st_txt, col = "below baseline", "#B25E00"
        else:
            st_txt, col = "normal", "#1B2230"
        lines.append(f'<div style="display:flex;justify-content:space-between;gap:8px;white-space:nowrap">'
                     f'<span>{name}</span><span><span class="mono" style="font-size:12px;color:#4E5767">'
                     f'{row[s]:.2f} {unit}</span> <b style="color:{col}">{st_txt}</b></span></div>')
    return (f'<div style="padding:18px;border-radius:10px;border:1px solid #E3E7EE;font:13px/1.9 Archivo,sans-serif;'
            f'color:#3A4254"><div class="lbl" style="margin-bottom:6px">Machine at capture</div>{"".join(lines)}'
            f'<div style="font-size:11px;color:#4E5767;margin-top:4px">vs. first {ds.engine.DriftConfig().baseline_n}'
            f' parts of the shift, ±{SIGMA:.0f} σ</div></div>')


def live_body():
    if ss.playing:
        if ss.cursor >= TOTAL:
            ss.playing = False
            st.rerun()
        ss.cursor = min(TOTAL, ss.cursor + ss.speed)
    cur = ss.cursor
    parts = P.iloc[:cur]
    row = parts.iloc[-1]
    now = row["ts"]
    labels_now = as_of(now)
    lot = row["lot_id"]
    lot_parts = parts[parts["lot_id"] == lot]
    raised = A[(A["lot_id"] == lot) & (A["ts"] <= now)]

    st.progress(cur / TOTAL, text=f"Shift replay: part {cur} of {TOTAL} · {now[11:19]}")
    for a in A[A["ts"] <= now].itertuples():          # every alert raised so far this shift
        theme.html(f'<div class="nk-banner" style="padding:12px 18px;border-radius:10px;background:#FFF6E5;'
                   f'border:1px solid #F6D79B;align-items:center">{theme.ICON_WARN}<div class="t" style="font-size:14px">'
                   f'Drift alert #{a.alert_id} on lot {escape(a.lot_id)} at {hhmm(a.ts)} · leading signal '
                   f'{escape(a.leading_signal)} · drift window from {hhmm(a.window_start)}</div></div>')
    left, right = st.columns([1, 2], gap="medium")

    # --- left column: lot, counts, rejects by type ----------------------------------
    with left:
        lot_pill = pill("Drift alert", "warn") if len(raised) else pill("No drift alert", "ok")
        theme.html(f'<div class="card" style="display:flex;flex-direction:column;gap:14px">'
                   f'<div style="display:flex;justify-content:space-between;align-items:flex-start">'
                   f'<div><div class="lbl">Lot</div><div style="font:700 24px Archivo,sans-serif;margin-top:8px">'
                   f'{escape(lot)}</div></div>{lot_pill}</div>'
                   f'<div><div class="lbl">Part in inspection</div><div style="font:600 16px \'IBM Plex Sans\','
                   f'sans-serif;margin-top:8px">{escape(row["recipe"])} · recipe {escape(rec["station_recipe"])}'
                   f'</div></div></div>')

        n_pass = int((lot_parts["verdict"] == "PASS").sum())
        n_rej = len(lot_parts) - n_pass
        if len(raised):
            a = raised.iloc[0]
            win = lot_parts[lot_parts["ts"] >= a["window_start"]]
            foot = (f'Drift window {hhmm(a["window_start"])} – {hhmm(min(now, a["window_end"]))} · '
                    f'{len(win)} parts scanned')
        else:
            foot = f'Lot {escape(lot)} · {len(lot_parts)} part{"s" if len(lot_parts) != 1 else ""} scanned since {hhmm(lot_parts["ts"].iloc[0])}'
        theme.html(f'<div class="card flush" style="display:grid;grid-template-columns:1fr 1fr">'
                   f'<div style="padding:20px;text-align:center;border-right:1px solid #EEF1F5">'
                   f'<div style="font:700 36px Archivo,sans-serif;color:#0B6B44">{n_pass}</div>'
                   f'<div class="lbl" style="margin-top:6px">Pass</div></div>'
                   f'<div style="padding:20px;text-align:center"><div style="font:700 36px Archivo,sans-serif;'
                   f'color:#C92A2A">{n_rej}</div><div class="lbl" style="margin-top:6px">Reject</div></div>'
                   f'<div style="grid-column:span 2;padding:12px 20px;border-top:1px solid #EEF1F5" class="sec">'
                   f'{foot}</div></div>')

        rej = lot_parts[lot_parts["verdict"] == "REJECT"]
        counts: dict[str, list[int]] = {}
        pending = 0
        for r in rej.itertuples():
            lab = labels_now.get(r.part_id)
            t = ds.defect_type(IMG.get(r.part_id))
            t = "Good part flagged" if t == "good" else nice(t)
            c = counts.setdefault(t, [0, 0])
            if lab == "real_defect":
                c[0] += 1
            elif lab == "false_alarm":
                c[1] += 1
            else:
                pending += 1
        dash = '<td class="sec">—</td>'
        rows = "".join(f'<tr><td>{escape(t)}</td>'
                       + (f'<td style="font-weight:600">{r_}</td>' if r_ else dash)
                       + (f'<td style="font-weight:600">{f_}</td>' if f_ else dash) + '</tr>'
                       for t, (r_, f_) in sorted(counts.items(), key=lambda kv: -sum(kv[1])) if r_ or f_)
        if not rows:
            rows = f'<tr><td colspan="3" class="sec">No labelled rejects in {escape(lot)} yet</td></tr>'
        note = (f'<div class="sec" style="padding:10px 20px;font-size:12px">{pending} reject(s) awaiting operator '
                f'label</div>') if pending else ""
        theme.html(f'<div class="card flush"><div class="lbl" style="padding:16px 20px">Rejects by type · operator '
                   f'label · {escape(lot)}</div><table class="nk"><thead><tr><th>Type</th><th>Real</th>'
                   f'<th>False alarm</th></tr></thead><tbody>{rows}</tbody></table>{note}</div>')

    # --- right column: current part --------------------------------------------------
    with right, st.container(key="card-current"):
        c = st.columns([3, 2], vertical_alignment="center")
        c[0].html(f'<div class="lbl">Current part</div><div style="font:700 20px Archivo,sans-serif;margin-top:6px">'
                  f'{escape(row["part_id"])} · {now[11:19]}</div>')
        c[1].segmented_control("Image view", ["Image", "Heatmap overlay"], key="view", label_visibility="collapsed")
        view = ss.view or "Heatmap overlay"
        path = row["heatmap_path"] if view == "Heatmap overlay" else IMG.get(row["part_id"])
        uri = state.thumb(path, 720) if path else None
        src = ("PatchCore heatmap over MVTec AD test image" if view == "Heatmap overlay"
               else "MVTec AD test image")
        img = (f'<img src="{uri}" alt="{escape(row["part_id"])}" style="max-width:100%;max-height:380px;'
               f'object-fit:contain;display:block">' if uri
               else '<div class="sec" style="color:#AEB6C8">Image file not on this machine (data/ and outputs/ '
                    'are not in git)</div>')
        label = labels_now.get(row["part_id"])
        rejected = row["verdict"] == "REJECT"
        if rejected:
            vbox = ("background:#FDECEC;border:1px solid #F5B5B5", "#8F1D1D", "#C92A2A")
        else:
            vbox = ("background:#E6F7EF;border:1px solid #BFE7D1", "#0B6B44", "#0B6B44")
        op = {"real_defect": "Operator: real defect", "false_alarm": "Operator: false alarm"}.get(
            label, "Operator label pending" if rejected else "No operator check needed")
        thr = rec["threshold"]
        score = float(row["score"])
        thr_pct, sc_pct = thr * 100, min(max(score, 0.0), 1.0) * 100
        score_box = (
            f'<div style="padding:18px;border-radius:10px;border:1px solid #E3E7EE"><div class="lbl">Anomaly score'
            f'</div><div style="font:700 28px Archivo,sans-serif;margin-top:8px">{score:.4f}</div>'
            f'<div style="height:8px;border-radius:4px;background:linear-gradient(90deg,#12A26B 0%,#12A26B {thr_pct:.1f}%,'
            f'#E03131 {thr_pct:.1f}%,#E03131 100%);margin-top:12px;position:relative">'
            f'<div style="position:absolute;left:{thr_pct:.1f}%;top:-5px;width:2px;height:18px;background:#0D1220"></div>'
            f'<div style="position:absolute;left:calc({sc_pct:.1f}% - 7px);top:-3px;width:14px;height:14px;'
            f'border-radius:50%;background:#fff;border:3px solid #1B2230;box-sizing:border-box"></div></div>'
            f'<div style="display:flex;justify-content:space-between;margin-top:8px" class="sec"><span>0</span>'
            f'<span>threshold {thr:.4f}</span><span>1</span></div></div>')
        theme.html(
            f'<div style="display:flex;flex-wrap:wrap;gap:20px">'
            f'<div style="flex:2 1 320px;height:380px;border-radius:10px;background:#1A1F2B;position:relative;'
            f'overflow:hidden;display:flex;align-items:center;justify-content:center">{img}'
            f'<div style="position:absolute;left:14px;bottom:12px;font:12px Archivo,sans-serif;color:#AEB6C8">'
            f'{src} · {escape(ds.defect_type(IMG.get(row["part_id"])) or "")}</div></div>'
            f'<div style="flex:1 1 240px;min-width:240px;display:flex;flex-direction:column;gap:14px">'
            f'<div style="padding:18px;border-radius:10px;{vbox[0]}"><div class="lbl" style="color:{vbox[1]}">Verdict'
            f'</div><div style="font:700 32px Archivo,sans-serif;color:{vbox[2]};margin-top:8px">{row["verdict"]}</div>'
            f'<div style="font:13px Archivo,sans-serif;color:{vbox[1]};margin-top:4px">{op}</div></div>'
            f'{score_box}{machine_html(row)}</div></div>')
        last = parts.iloc[-8:]
        tiles = "".join(thumb_html(r, view, i == len(last) - 1) for i, (_, r) in enumerate(last.iterrows()))
        theme.html(f'<div><div class="lbl" style="margin-bottom:10px">Last {len(last)} parts</div>'
                   f'<div style="display:grid;grid-template-columns:repeat(8,minmax(0,1fr));gap:8px">{tiles}</div></div>')

    # --- trend -----------------------------------------------------------------------
    with st.container(key="card-trend"):
        events = []
        if S and S["alert_ts"] <= now:
            if S["onset_ts"]:
                events.append({"ts": S["onset_ts"], "label": f"{hhmm(S['onset_ts'])} {S['leading_signal']} onset",
                               "kind": "onset"})
            events.append({"ts": S["alert_ts"], "label": f"{hhmm(S['alert_ts'])} drift alert", "kind": "alert"})
        if S and S["first_reject_ts"] and S["first_reject_ts"] <= now:
            events.append({"ts": S["first_reject_ts"], "label": f"{hhmm(S['first_reject_ts'])} first real defect",
                           "kind": "reject"})
        sb = ds.score_baseline()
        st.html('<div class="lbl">Score of passing parts vs vibration · change from baseline</div>')
        if sb and len(parts) > 20:
            drift = ds.load_drift(parts)
            st.altair_chart(charts.overlay(drift, sb, BASE["vib_rms"], events, height=200), width="stretch")
            st.caption("Both lines are rolling means (20 parts) in standard deviations from their own baseline "
                       "(first parts of the shift), so they share one axis. Raw values in the tooltip.")
        else:
            st.caption("Not enough parts replayed yet for a trend.")


st.fragment(run_every=1.0 if ss.playing else None)(live_body)()
