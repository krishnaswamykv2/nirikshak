"""PNG chart of a drift result: score trend (top) and sensors as z-scores vs baseline (bottom)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from nirikshak.drift.engine import DriftResult, rolling_mean  # noqa: E402

INK, INK2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
SERIES = {"score": "#257de0", "vib_rms": "#f47230", "current_a": "#00b894", "temp_c": "#6a4ce2"}
CRITICAL = "#d03b3b"
WINDOW_FILL = "#f2a600"
LABELS = {"vib_rms": "Vibration RMS", "current_a": "Motor current", "temp_c": "Motor temp"}


def _dt(ts):
    return [datetime.fromisoformat(t) for t in ts]


def _style(ax):
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=INK2, labelsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def plot_drift(parts: list[dict], res: DriftResult, out_path: str | Path, reject_threshold: float | None = None,
               window: int = 20) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    t_all = _dt([p["ts"] for p in parts])
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 7.5), sharex=True, gridspec_kw={"height_ratios": [3, 2]})
    fig.patch.set_facecolor(SURFACE)
    for ax in (ax1, ax2):
        _style(ax)

    # lot boundaries
    lots = []
    for i, p in enumerate(parts):
        if i == 0 or p["lot_id"] != parts[i - 1]["lot_id"]:
            lots.append((t_all[i], p["lot_id"]))
    for t, lot in lots:
        for ax in (ax1, ax2):
            ax.axvline(t, color=GRID, linewidth=1, zorder=0)
        ax1.text(t, 1.0, f" {lot}", transform=ax1.get_xaxis_transform(), color=INK2, fontsize=9, va="bottom")

    # drift windows + alert markers
    for a in res.alerts:
        ws, we, at = _dt([a["window_start"], a["window_end"], a["ts"]])
        for ax in (ax1, ax2):
            ax.axvspan(ws, we, color=WINDOW_FILL, alpha=0.14, linewidth=0, zorder=0)
            ax.axvline(at, color=INK, linewidth=1.2, linestyle=(0, (4, 3)))
        ax1.annotate(f"ALERT {at:%H:%M}", (at, 0.97), xycoords=("data", "axes fraction"),
                     xytext=(4, 0), textcoords="offset points", fontsize=9, color=INK, va="top", weight="bold")
        ax1.annotate(f"drift window {ws:%H:%M}–{we:%H:%M}", (ws, 0.03), xycoords=("data", "axes fraction"),
                     xytext=(4, 0), textcoords="offset points", fontsize=8.5, color=INK2, va="bottom")

    # top: scores
    pass_p = [p for p in parts if p["verdict"] == "PASS"]
    rej_p = [p for p in parts if p["verdict"] == "REJECT"]
    ax1.scatter(_dt([p["ts"] for p in pass_p]), [p["score"] for p in pass_p], s=9, color="#b4b4b4",
                linewidths=0, label="PASS part score", zorder=2)
    if rej_p:
        ax1.scatter(_dt([p["ts"] for p in rej_p]), [p["score"] for p in rej_p], s=22, marker="x",
                    color=CRITICAL, linewidths=1.4, label=f"REJECT ({len(rej_p)})", zorder=3)
    ax1.plot(_dt(res.pass_ts), res.rolling, color=SERIES["score"], linewidth=2,
             label=f"Rolling mean of PASS scores (n={window})", zorder=4)
    ax1.axhline(res.threshold, color=SERIES["score"], linewidth=1, linestyle=(0, (2, 2)))
    ax1.text(t_all[-1], res.threshold, f"alert threshold {res.threshold:.3f}", color=INK2, fontsize=8.5,
             va="bottom", ha="right")
    if reject_threshold is not None:
        ax1.axhline(reject_threshold, color=CRITICAL, linewidth=1, linestyle=(0, (2, 2)))
        ax1.text(t_all[-1], reject_threshold, f"reject threshold {reject_threshold:.2f}", color=INK2,
                 fontsize=8.5, va="bottom", ha="right")
    ax1.set_ylabel("Anomaly score", color=INK2, fontsize=10)
    ax1.legend(loc="upper left", frameon=False, fontsize=9, labelcolor=INK)

    # bottom: sensors, rolling mean z-score vs each sensor's own baseline (one shared axis)
    onset_by_sensor = {}
    for o in res.sensor_onsets:
        onset_by_sensor.setdefault(o["sensor"], o)
    for sensor, color in SERIES.items():
        if sensor == "score":
            continue
        v = np.array([p[sensor] for p in parts], dtype=float)
        o = onset_by_sensor.get(sensor)
        mu = o["baseline_mean"] if o else np.mean(v[:100])
        sd = o["baseline_sd"] if o else np.std(v[:100])
        # centred window for display, so the curve is not shifted later in time
        zr = np.roll(rolling_mean((v - mu) / sd, window), -(window // 2))
        zr[len(zr) - window // 2:] = np.nan
        ax2.plot(t_all, zr, color=color, linewidth=2, label=LABELS[sensor])
        if o and o.get("related") and o["onset_ts"]:
            ot = datetime.fromisoformat(o["onset_ts"])
            ax2.axvline(ot, color=color, linewidth=1.2, linestyle=(0, (4, 3)))
            ax2.annotate(f"{LABELS[sensor]} onset {ot:%H:%M}", (ot, 0.95), xycoords=("data", "axes fraction"),
                         xytext=(-4, 0), textcoords="offset points", ha="right", va="top", fontsize=8.5,
                         color=INK)
    ax2.set_ylabel(f"Sensor z-score\n(centred mean n={window})", color=INK2, fontsize=10)
    ax2.legend(loc="upper left", frameon=False, fontsize=9, labelcolor=INK)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax2.set_xlabel(f"Time ({t_all[0]:%Y-%m-%d})", color=INK2, fontsize=10)

    if res.alerts:
        a = res.alerts[0]
        lead = f", leading signal {a['leading_signal']} +{a['lead_min']:.1f} min" if a["lead_min"] else ""
        title = f"Drift detected in {a['lot_id']}{lead}"
    else:
        title = "No drift detected"
    fig.suptitle(title, x=0.06, ha="left", fontsize=13, color=INK, weight="bold")
    fig.tight_layout(rect=(0, 0, 0.97, 0.96))
    fig.savefig(out_path, dpi=150, facecolor=SURFACE)
    plt.close(fig)
    return out_path
