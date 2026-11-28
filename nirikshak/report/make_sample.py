"""Build the sample 8D JSON + evidence images for complaint "Lot 47: 3 cracked parts".

All facts (part IDs, timestamps, counts, window) are computed in Python from the
sample shift in nirikshak/sample_data.py. Only the narrative text is hand-written,
standing in for what the report agent will later write.

    python -m nirikshak.report.make_sample
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from nirikshak import sample_data as sd  # noqa: E402

SAMPLES = Path(__file__).parent / "samples"
JSON_PATH = SAMPLES / "lot47_8d.json"


def _hhmm(ts: str) -> str:
    return datetime.fromisoformat(ts).strftime("%H:%M")


def drift_chart(df, d, path: Path) -> None:
    roll = d["rolling"]
    t = [datetime.fromisoformat(x) for x in df["ts"]]
    tr = [datetime.fromisoformat(x) for x in roll["ts"]]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9, 5.2), sharex=True,
                                   gridspec_kw={"height_ratios": [3, 2]})
    ws, we = datetime.fromisoformat(d["window_start"]), datetime.fromisoformat(d["window_end"])
    for ax in (ax1, ax2):
        ax.axvspan(ws, we, color="#f4a261", alpha=0.15, lw=0)
        ax.grid(alpha=0.25)
        ax.spines[["top", "right"]].set_visible(False)

    rej = df[df["verdict"] == "REJECT"]
    ax1.scatter(tr, roll["score"], s=6, color="#8d99ae", label="PASS score")
    ax1.scatter([datetime.fromisoformat(x) for x in rej["ts"]], rej["score"], s=18,
                color="#d62828", marker="x", label="REJECT")
    ax1.plot(tr, roll["roll"], color="#1d3557", lw=2, label="Rolling mean (PASS, n=20)")
    ax1.axhline(sd.THRESHOLD, color="#d62828", ls="--", lw=1, label=f"Reject threshold {sd.THRESHOLD}")
    ax1.axhline(d["limit"], color="#e76f51", ls=":", lw=1.2, label=f"Drift limit {d['limit']}")
    for k, pid in enumerate(sd.part_id(i) for i in sd.ESCAPED_PARTS):
        r = df[df["part_id"] == pid].iloc[0]
        xy = (datetime.fromisoformat(r["ts"]), r["score"])
        ax1.scatter(*xy, s=40, facecolors="none", edgecolors="#6a040f", lw=1.2, zorder=5)
        ax1.annotate(pid, xy, fontsize=7, color="#6a040f", ha="right",
                     xytext=(-10, 22 - 14 * k), textcoords="offset points",
                     arrowprops={"arrowstyle": "-", "color": "#6a040f", "lw": 0.6})
    ax1.axvline(datetime.fromisoformat(d["alert_ts"]), color="#e76f51", lw=1)
    ax1.text(datetime.fromisoformat(d["alert_ts"]), 0.62, f" Drift alert {_hhmm(d['alert_ts'])}",
             fontsize=8, color="#e76f51")
    ax1.set_ylabel("Anomaly score")
    ax1.set_ylim(0, 0.68)
    ax1.legend(fontsize=7, loc="upper left", ncol=2, frameon=False)
    ax1.text(datetime.fromisoformat(d["alert_ts"]), 0.02, "  circled: parts returned cracked by OEM", fontsize=7, color="#6a040f")
    ax1.set_title(f"Lot {sd.LOT_ID} - anomaly score trend and vibration (sample data)", fontsize=10)

    ax2.plot(t, df["vib_rms"], color="#adb5bd", lw=0.8, label="Vibration RMS")
    ax2.plot(t, d["vib_roll"], color="#2a9d8f", lw=2, label="Rolling mean (n=20)")
    ax2.axvline(datetime.fromisoformat(d["vib_alert_ts"]), color="#2a9d8f", lw=1)
    ax2.text(datetime.fromisoformat(d["vib_alert_ts"]), 2.55,
             f"Vibration leaves baseline {_hhmm(d['vib_alert_ts'])} ", fontsize=8,
             color="#2a9d8f", ha="right")
    ax2.set_ylabel("Vib RMS (mm/s)")
    ax2.legend(fontsize=7, loc="upper left", frameon=False)
    ax2.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%H:%M"))
    ax2.set_xlabel("Time, 26 Nov 2026 (Shift B)")
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def heatmap(pid: str, seed: int, path: Path) -> None:
    """Synthetic metal-nut image with a hairline crack and an anomaly heatmap overlay."""
    rng = np.random.default_rng(seed)
    n = 256
    y, x = np.mgrid[0:n, 0:n] - n / 2
    r, th = np.hypot(x, y), np.arctan2(y, x)
    hexr = 100 / np.cos((th % (np.pi / 3)) - np.pi / 6)
    body = (r < hexr * 0.95) & (r > 42)
    img = 0.15 + body * (0.55 + 0.12 * np.cos(th * 2) + rng.normal(0, 0.03, (n, n)))
    img += body * 0.12 * np.exp(-((r - 60) ** 2) / 60)     # chamfer highlight

    ang = rng.uniform(0, 2 * np.pi)
    crack_r = np.linspace(40, 80, 60)
    wob = np.cumsum(rng.normal(0, 0.012, 60))
    cx, cy = crack_r * np.cos(ang + wob), crack_r * np.sin(ang + wob)
    heat = np.zeros((n, n))
    for px, py in zip(cx, cy):
        d2 = (x - px) ** 2 + (y - py) ** 2
        img -= body * 0.45 * np.exp(-d2 / 1.5)
        heat += np.exp(-d2 / 90)
    heat = heat / heat.max() + rng.normal(0, 0.03, (n, n))
    img = np.clip(img, 0, 1)

    fig, axes = plt.subplots(1, 2, figsize=(5, 2.6))
    axes[0].imshow(img, cmap="gray", vmin=0, vmax=1)
    axes[0].set_title("Captured image", fontsize=8)
    axes[1].imshow(img, cmap="gray", vmin=0, vmax=1)
    axes[1].imshow(np.clip(heat, 0, 1), cmap="jet", alpha=0.45, vmin=0, vmax=1)
    axes[1].set_title("Anomaly heatmap", fontsize=8)
    for a in axes:
        a.axis("off")
    fig.suptitle(f"{pid} (synthetic sample)", fontsize=9)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def build() -> Path:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    df = sd.chain(sd.make_shift())
    d = sd.drift_analysis(df)
    ok, n_rows, _ = sd.verify(df)

    drift_chart(df, d, SAMPLES / "drift_chart.png")
    escaped = [sd.part_id(i) for i in sd.ESCAPED_PARTS]
    heat_paths = []
    for k, pid in enumerate(escaped):
        p = f"heatmap_{pid}.png"
        heatmap(pid, 100 + k, SAMPLES / p)
        heat_paths.append(p)

    by_id = df.set_index("part_id")
    in_win = df[(df["ts"] >= d["window_start"]) & (df["ts"] <= d["window_end"])]
    rejects = df[df["verdict"] == "REJECT"]
    suspects = in_win[in_win["verdict"] == "PASS"]
    containment = [{
        "part_id": r.part_id, "ts": r.ts, "score": float(r.score), "verdict": r.verdict,
        "reason": "OEM-reported crack" if r.part_id in escaped else "PASS inside drift window",
        "action": "Return from OEM, 100% re-inspect" if r.part_id in escaped
                  else "Quarantine + 100% re-inspect",
    } for r in suspects.itertuples()]
    containment += [{
        "part_id": r.part_id, "ts": r.ts, "score": float(r.score), "verdict": r.verdict,
        "reason": "Rejected at station", "action": "Red bin, scrap after analysis",
    } for r in rejects.itertuples()]

    ws, we, al = _hhmm(d["window_start"]), _hhmm(d["window_end"]), _hhmm(d["alert_ts"])
    vib, fr = _hhmm(d["vib_alert_ts"]), _hhmm(d["first_reject_ts"])
    lead = int((datetime.fromisoformat(d["alert_ts"]) - datetime.fromisoformat(d["vib_alert_ts"])).total_seconds() // 60)
    gap = int((datetime.fromisoformat(d["first_reject_ts"]) - datetime.fromisoformat(d["alert_ts"])).total_seconds() // 60)
    esc_scores = ", ".join(f"{p} ({by_id.loc[p, 'score']:.2f})" for p in escaped)

    report = {
        "report_id": "8D-2026-0047",
        "status": "DRAFT - awaiting human sign-off",
        "generated_at": "2026-11-28T10:15:00",
        "generated_by": "Nirikshak report agent (sample data)",
        "complaint": {
            "complaint_id": "CMP-2026-0112",
            "ts": "2026-11-28T09:40:00",
            "text": "Lot 47: 3 cracked parts",
            "customer": "OEM customer (sample)",
            "part_name": "M8 flange nut, zinc plated",
            "recipe": sd.RECIPE,
            "lot_id": sd.LOT_ID,
            "lot_size": int(len(df)),
        },
        "D1_team": {
            "members": [
                {"name": "R. Iyer", "role": "Team leader", "function": "Quality Head"},
                {"name": "S. Patil", "role": "Process owner", "function": "Production, Line 2"},
                {"name": "A. Khan", "role": "Maintenance", "function": "Tooling & fixtures"},
                {"name": "M. Das", "role": "Customer interface", "function": "Customer Quality"},
                {"name": "Nirikshak", "role": "Evidence & analysis", "function": "AI quality engineer (draft only)"},
            ],
            "evidence": [],
        },
        "D2_problem": {
            "summary": (f"The customer reported 3 cracked parts from lot {sd.LOT_ID} at incoming inspection. "
                        f"Ledger trace links them to {esc_scores}, all inspected on Shift B on 26 Nov 2026 "
                        f"and passed just below the reject threshold of {sd.THRESHOLD}."),
            "is_is_not": [
                {"q": "What", "is": "Radial hairline crack from bore to flank", "is_not": "Thread damage, plating defects"},
                {"q": "Where", "is": f"Lot {sd.LOT_ID}, Line 2, recipe {sd.RECIPE}", "is_not": "Other lots or lines"},
                {"q": "When", "is": f"26 Nov 2026, Shift B, {ws}-{we}", "is_not": f"Before {ws} or after tool change"},
                {"q": "How many", "is": f"3 confirmed at customer; {len(suspects)} PASS parts at risk", "is_not": "Parts outside the drift window"},
            ],
            "evidence": escaped + [d["window_start"], d["window_end"]],
        },
        "D3_containment": {
            "summary": (f"All {len(suspects)} PASS parts inspected inside the drift window ({ws}-{we}) are "
                        f"listed for quarantine and 100% re-inspection, including the 3 parts returned by the "
                        f"customer. The {len(rejects)} parts rejected at the station are held in the red bin. "
                        f"Parts outside the window kept baseline scores and are not suspect."),
            "actions": [
                {"action": f"Quarantine {len(suspects)} suspect parts (Annex A)", "owner": "S. Patil", "due": "2026-11-28"},
                {"action": "Customer stock sort: lot L47, part IDs in Annex A", "owner": "M. Das", "due": "2026-11-29"},
                {"action": "Hold dispatch of all Line 2 output pending D4", "owner": "R. Iyer", "due": "2026-11-28"},
            ],
            "evidence": ["Annex A containment list", d["window_start_part"], d["window_end_part"]],
        },
        "D4_root_cause": {
            "statement": (f"Fixture clamp wear on Line 2 increased vibration, which led to micro-cracking at the bore. "
                          f"Vibration RMS left its baseline ({d['vib_baseline']} mm/s) at {vib} ({d['vib_alert_part']}), "
                          f"{lead} min before the anomaly-score trend crossed its drift limit at {al} ({d['alert_part']}). "
                          f"The first station reject came at {fr} ({d['first_reject_part']})."),
            "leading_signal": "vib_rms",
            "five_why": [
                "Why cracked? Parts were stressed during pressing.",
                "Why stressed? Excess vibration at the press fixture.",
                "Why vibration? Clamp pad worn, part not seated firmly.",
                "Why worn pad not caught? Pad change is time-based, not condition-based.",
                "Why escaped? Cracked parts scored just under the reject threshold; the drift alert was not acted on before dispatch.",
            ],
            "escape_point": (f"The drift alert at {al} came {gap} min before the first reject, "
                             f"but no hold rule tied alerts to dispatch."),
            "evidence": ["drift_chart", d["vib_alert_part"], d["alert_part"], d["first_reject_part"]] + escaped,
        },
        "D5_corrective_action": {
            "actions": [
                {"action": "Replace clamp pads on Line 2 fixture; add vibration limit interlock", "owner": "A. Khan", "due": "2026-12-02"},
                {"action": "Drift alert automatically places current lot on dispatch hold", "owner": "R. Iyer", "due": "2026-12-05"},
                {"action": "Review reject threshold for recipe metal_nut_v1 using labelled crack images", "owner": "R. Iyer", "due": "2026-12-09"},
            ],
            "evidence": ["drift_chart"],
        },
        "D6_implementation_validation": {
            "summary": "Validation plan: run 3 shifts after pad change and confirm the rolling PASS score and vibration RMS stay at baseline.",
            "validation": [
                {"check": "Rolling PASS score below drift limit", "target": f"< {d['limit']}", "result": "Pending"},
                {"check": "Vibration RMS rolling mean", "target": f"~{d['vib_baseline']} mm/s", "result": "Pending"},
                {"check": "Zero cracks in re-inspection of quarantined parts", "target": "0 escapes", "result": "Pending"},
            ],
            "evidence": [],
        },
        "D7_prevent_recurrence": {
            "actions": [
                {"action": "Condition-based clamp pad replacement on vibration trend (all presses)", "owner": "A. Khan", "due": "2026-12-15"},
                {"action": "Update PFMEA and control plan: vibration as a monitored characteristic", "owner": "R. Iyer", "due": "2026-12-15"},
                {"action": "Operator training: response to drift alerts", "owner": "S. Patil", "due": "2026-12-12"},
            ],
            "evidence": [],
        },
        "D8_closure": {
            "summary": "Closure pending validation results in D6 and human sign-off. Nothing is sent to the customer automatically.",
            "signed_by": None,
            "signed_at": None,
        },
        "evidence": {
            "lot_id": sd.LOT_ID,
            "parts": [{"part_id": p, "ts": by_id.loc[p, "ts"], "score": float(by_id.loc[p, "score"]),
                       "verdict": by_id.loc[p, "verdict"], "vib_rms": float(by_id.loc[p, "vib_rms"]),
                       "heatmap_path": h} for p, h in zip(escaped, heat_paths)],
            "drift_window": {"start": d["window_start"], "end": d["window_end"],
                             "start_part": d["window_start_part"], "end_part": d["window_end_part"],
                             "alert_ts": d["alert_ts"], "alert_part": d["alert_part"],
                             "leading_signal": "vib_rms", "leading_signal_ts": d["vib_alert_ts"]},
            "drift_chart_path": "drift_chart.png",
            "heatmap_paths": heat_paths,
            "containment_list": containment,
            "ledger": {"rows_checked": n_rows, "chain_ok": ok, "head_hash": df.iloc[-1]["row_hash"]},
        },
    }
    JSON_PATH.write_text(json.dumps(report, indent=2))
    return JSON_PATH


if __name__ == "__main__":
    print(f"wrote {build()}")
