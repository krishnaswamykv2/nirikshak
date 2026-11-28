"""Altair charts for the dashboard.

The PASS score and vibration have different units, so they are never put on two y-axes: the
overlay chart shows both as "change from baseline in standard deviations" (each against its
own baseline from the drift engine: the first `baseline_n` parts). Raw values are in the
tooltips and in the raw-unit panels of the Drift page.
"""
from __future__ import annotations

import altair as alt
import pandas as pd

SCORE = "#3B3FD8"
VIB = "#E8890C"
INK = "#1B2230"
GREY = "#4E5767"
GRID = "#EEF1F5"
MARK = {"onset": "#B25E00", "alert": "#7A3E00", "reject": "#C92A2A"}
SENSOR_COLOR = {"vib_rms": VIB, "current_a": "#2B8A9E", "temp_c": "#8C5BD6"}
SENSOR_LABEL = {"vib_rms": "Vibration RMS (mm/s)", "current_a": "Motor current (A)", "temp_c": "Motor temp (°C)"}


def _cfg(chart):
    return (chart.configure(font="IBM Plex Sans", background="transparent")
            .configure_view(stroke=None)
            .configure_axis(labelFont="Archivo", labelColor=GREY, labelFontSize=12, titleFont="IBM Plex Mono",
                            titleColor=GREY, titleFontSize=11, titleFontWeight=600, gridColor=GRID,
                            domainColor="#D5DAE3", tickColor="#D5DAE3")
            .configure_legend(labelFont="Archivo", labelColor=GREY, labelFontSize=12, orient="top",
                              title=None, symbolStrokeWidth=3, symbolType="stroke", direction="horizontal")
            .configure_text(font="IBM Plex Sans"))


def _x(title=None):
    return alt.X("t:T", title=title, axis=alt.Axis(format="%H:%M", labelAngle=0, tickCount=8))


def markers_df(events: list[dict]) -> pd.DataFrame:
    """events: {"ts", "label", "kind"} -> DataFrame for rule + text layers."""
    if not events:
        return pd.DataFrame(columns=["t", "label", "kind"])
    df = pd.DataFrame(events).sort_values("ts").reset_index(drop=True)
    df["t"] = pd.to_datetime(df["ts"])
    df["c"] = df["kind"].map(MARK).fillna(INK)
    df["y"] = 4 + 17 * (df.index % 3)          # stagger labels so close events do not overlap
    return df


def _marker_layers(m: pd.DataFrame, labels: bool = True):
    if m.empty:
        return []
    color = alt.Color("c:N", scale=None, legend=None)     # literal colours: no shared scale with the series
    rule = alt.Chart(m).mark_rule(strokeWidth=2, strokeDash=[5, 4]).encode(
        x="t:T", color=color, tooltip=[alt.Tooltip("label:N", title="Event"),
                                       alt.Tooltip("t:T", format="%H:%M:%S", title="Time")])
    text = alt.Chart(m).mark_text(align="left", baseline="top", dx=5, dy=4, fontSize=12, fontWeight=600).encode(
        x="t:T", y=alt.Y("y:Q", scale=None), text="label:N", color=color)
    return [rule, text] if labels else [rule]


def overlay(drift: pd.DataFrame, score_base: tuple[float, float], vib_base: tuple[float, float],
            events: list[dict], height: int = 220):
    """Rolling PASS score and rolling vibration, both in σ from their own baseline, one y-axis."""
    d = drift.assign(t=pd.to_datetime(drift["ts"]))
    d["Rolling PASS score"] = (d["rolling_pass_score"] - score_base[0]) / score_base[1]
    d["Vibration RMS"] = (d["vib_roll"] - vib_base[0]) / vib_base[1]
    long = d.melt(id_vars=["t", "part_id", "rolling_pass_score", "vib_roll"],
                  value_vars=["Rolling PASS score", "Vibration RMS"], var_name="series", value_name="sigma")
    long = long.dropna(subset=["sigma"])
    color = alt.Color("series:N", scale=alt.Scale(domain=["Rolling PASS score", "Vibration RMS"],
                                                  range=[SCORE, VIB]))
    hover = alt.selection_point(fields=["t"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    base = alt.Chart(long).encode(x=_x())
    lines = base.mark_line(strokeWidth=2.5, interpolate="monotone").encode(
        y=alt.Y("sigma:Q", title="Change from baseline (σ)"), color=color)
    pts = base.mark_point(size=70, filled=True, stroke="white", strokeWidth=2).encode(
        y="sigma:Q", color=alt.Color("series:N", scale=alt.Scale(domain=["Rolling PASS score", "Vibration RMS"],
                                                                 range=[SCORE, VIB]), legend=None), opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip("part_id:N", title="Part"), alt.Tooltip("t:T", format="%H:%M:%S", title="Time"),
                 alt.Tooltip("rolling_pass_score:Q", format=".3f", title="Rolling PASS score"),
                 alt.Tooltip("vib_roll:Q", format=".2f", title="Vibration RMS (mm/s)"),
                 alt.Tooltip("series:N"), alt.Tooltip("sigma:Q", format="+.1f", title="σ from baseline")]
    ).add_params(hover)
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color="#D5DAE3").encode(y="y:Q")
    layers = [zero, lines, pts, *_marker_layers(markers_df(events))]
    return _cfg(alt.layer(*layers).resolve_scale(color="independent").properties(height=height))


def score_panel(drift: pd.DataFrame, reject_threshold: float, drift_limit: float | None, events: list[dict],
                height: int = 230):
    """Raw anomaly scores (dots), rolling PASS mean (line), reject threshold and drift limit."""
    d = drift.assign(t=pd.to_datetime(drift["ts"]))
    x = _x()
    pts = alt.Chart(d).mark_circle(size=22, opacity=0.55).encode(
        x=x, y=alt.Y("score:Q", title="Anomaly score"),
        color=alt.Color("verdict:N", scale=alt.Scale(domain=["PASS", "REJECT"], range=["#9AA3B5", "#E03131"]),
                        legend=alt.Legend(title=None, symbolType="circle", symbolStrokeWidth=0)),
        tooltip=[alt.Tooltip("part_id:N", title="Part"), alt.Tooltip("t:T", format="%H:%M:%S", title="Time"),
                 alt.Tooltip("score:Q", format=".4f"), "verdict:N"])
    roll = alt.Chart(d).mark_line(color=SCORE, strokeWidth=2.5).encode(
        x=x, y="rolling_pass_score:Q",
        tooltip=[alt.Tooltip("part_id:N", title="Part"),
                 alt.Tooltip("rolling_pass_score:Q", format=".4f", title="Rolling PASS score")])
    refs = [{"y": reject_threshold, "label": f"reject threshold {reject_threshold:.4f}", "c": "#C92A2A", "dy": -7}]
    if drift_limit is not None:      # label the lower line below it, so close lines do not collide
        refs.append({"y": drift_limit, "label": f"drift limit {drift_limit:.3f}", "c": MARK["alert"], "dy": 9})
    r = pd.DataFrame(refs)
    rules = alt.Chart(r).mark_rule(strokeDash=[2, 3], strokeWidth=1.5).encode(
        y="y:Q", color=alt.Color("c:N", scale=None))
    rtext = alt.layer(*[alt.Chart(r.iloc[[i]]).mark_text(align="left", dy=int(r["dy"].iloc[i]), fontSize=11,
                                                          fontWeight=600).encode(
        y="y:Q", x=alt.value(6), text="label:N", color=alt.Color("c:N", scale=None)) for i in range(len(r))])
    return _cfg(alt.layer(pts, roll, rules, rtext, *_marker_layers(markers_df(events)))
                .resolve_scale(color="independent").properties(height=height))


def sensor_panel(parts: pd.DataFrame, sensor: str, events: list[dict], height: int = 150):
    d = parts[["part_id", "ts", sensor]].assign(t=pd.to_datetime(parts["ts"]))
    d["roll"] = d[sensor].rolling(20, min_periods=10).mean()
    c = SENSOR_COLOR.get(sensor, INK)
    raw = alt.Chart(d).mark_circle(size=12, opacity=0.35, color=c).encode(
        x=_x(), y=alt.Y(f"{sensor}:Q", title=SENSOR_LABEL.get(sensor, sensor), scale=alt.Scale(zero=False)),
        tooltip=[alt.Tooltip("part_id:N", title="Part"), alt.Tooltip("t:T", format="%H:%M:%S", title="Time"),
                 alt.Tooltip(f"{sensor}:Q", format=".2f")])
    roll = alt.Chart(d).mark_line(color=c, strokeWidth=2.5).encode(x=_x(), y="roll:Q")
    return _cfg(alt.layer(raw, roll, *_marker_layers(markers_df(events), labels=False))
                .resolve_scale(color="independent").properties(height=height))
