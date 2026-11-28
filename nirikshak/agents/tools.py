"""Plain-Python tools for the agents: the facts brief and past-8D retrieval. No LLM here."""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from nirikshak import data_source as ds
from nirikshak.drift import engine
from nirikshak.inspect.recipe import load_scores

KB_DIR = Path(__file__).parent / "kb" / "past_8d"


def facts_brief(f: dict, defect: str, quantity: int | None) -> dict:
    """Small flat dict of ledger facts (rounded as they may appear in text) for the LLM prompt.

    Every number the LLM is allowed to write comes from here (see guards.number_guard).
    """
    a, o, fr, res = f["alert"], f["onset"], f["first_reject"], f["res"]
    ws, we = a["window_start"], a["window_end"]
    has_onset = bool(o and o["onset_ts"])
    sig = a["leading_signal"] if has_onset else "none"
    b = {
        "lot": f["lot"], "recipe": f["recipe"], "lot_size": f["lot_size"], "shifts": "/".join(f["shifts"]),
        "date": datetime.fromisoformat(ws).strftime("%d %b %Y"), "date_iso": ws[:10],
        "complaint_defect": defect, "complaint_quantity": quantity,
        "window_start": ds._hhmm(ws), "window_end": ds._hhmm(we),
        "window_first_part": f["start_part"], "window_last_part": f["end_part"],
        "parts_in_window": len(f["window"]), "station_rejects": len(f["rejects"]),
        "confirmed_real_defects": f["confirmed"], "false_alarms": f["false_alarms"],
        "suspect_pass_parts": len(f["suspects"]),
        "leading_signal": sig,
        "quiet_sensors": [s for s in engine.SENSORS if s != sig],
        "score_baseline": round(res.baseline_mean, 3), "drift_limit": round(res.threshold, 3),
        "reject_threshold": round(ds.THRESHOLD, 2),
        "alert_time": ds._hhmm(a["ts"]), "alert_part": f["alert_part"],
    }
    if has_onset:
        b.update({
            "leading_signal_baseline": round(o["baseline_mean"], 2),
            "leading_signal_onset": ds._hhmm(o["onset_ts"]), "onset_part": f["onset_part"],
            "lead_time_min": round(ds._min_between(o["onset_ts"], ws), 1),
            "onset_to_alert_min": round(ds._min_between(o["onset_ts"], a["ts"]), 1),
            "correlation_r": round(o["corr"], 2),
        })
    if fr:
        b.update({"first_confirmed_reject_time": ds._hhmm(fr["ts"]),
                  "first_confirmed_reject_part": fr["part_id"],
                  "alert_to_first_reject_min": round(ds._min_between(a["ts"], fr["ts"]), 1)})
    seen, not_seen = defect_types(f)
    b.update({"defect_types_seen": seen, "defect_types_not_seen": not_seen,
              "confirmed_reject_parts": sorted(p["part_id"] for p in f["rejects"]
                                               if p["operator_label"] == "real_defect")})
    return b


def why_step1(b: dict) -> str:
    """5-Why step 1, from the ledger: what the defective parts have in common (no LLM)."""
    seen = b.get("defect_types_seen") or {}
    types = ", ".join(f"{k} x{v}" for k, v in seen.items()) or "the confirmed defects"
    sig = b.get("leading_signal")
    if sig and sig != "none" and b.get("correlation_r") is not None:
        quiet = " and ".join(b.get("quiet_sensors") or [])
        return (f"Why were threads damaged ({types})? Because the parts were made in the drift window, while "
                f"{sig} was above its baseline {b['leading_signal_baseline']:.2f} and moved with the anomaly "
                f"score (r={b['correlation_r']:.2f}); {quiet} did not change.")
    return (f"Why were threads damaged ({types})? Because the parts were made in the drift window; "
            f"no machine sensor changed with the anomaly score.")


def timing_sentence(b: dict) -> str:
    """The order of events with times and gaps, written from the ledger (never by the LLM)."""
    sig, onset, fr = b.get("leading_signal"), b.get("leading_signal_onset"), b.get("first_confirmed_reject_time")
    parts = []
    if onset:
        parts.append(f"{sig} left its baseline at {onset} ({b['onset_part']})")
        parts.append(f"the drift alert followed at {b['alert_time']} ({b['alert_part']}), "
                     f"{b['onset_to_alert_min']:.1f} min after that onset")
    else:
        parts.append(f"the drift alert came at {b['alert_time']} ({b['alert_part']}) with no sensor moving first")
    if fr:
        gap = b["alert_to_first_reject_min"]
        rel = f"{gap:.1f} min after the alert" if gap >= 0 else f"{-gap:.1f} min before the alert"
        parts.append(f"the first confirmed real-defect reject came at {fr} ({b['first_confirmed_reject_part']}), {rel}")
    return f"Sequence from the ledger: {'; '.join(parts)}."


def defect_types(f: dict) -> tuple[dict[str, int], list[str]]:
    """Defect types of the confirmed real_defect rejects in the drift window, with counts, and the
    recipe's defect types not seen there. The type is the class folder of the inspected image
    (in simulation: the replayed MVTec AD test image; stands in for the operator's defect class)."""
    seen = Counter(Path(f["image_paths"][p["part_id"]]).parent.name for p in f["rejects"]
                   if p["operator_label"] == "real_defect" and f["image_paths"].get(p["part_id"]))
    known = sorted({r["defect_type"] for r in load_scores(f["recipe"])} - {"good"})
    return dict(seen.most_common()), [t for t in known if t not in seen]


# --- what the LLM sees: plain-English labels + glossary -------------------------------

LABELS = {
    "lot": "Lot", "recipe": "Part type (inspection recipe)", "lot_size": "Parts inspected in the lot",
    "shifts": "Shift", "date": "Production date",
    "complaint_defect": "Customer complaint: defect reported",
    "complaint_quantity": "Customer complaint: number of parts reported",
    "window_start": "Drift window start", "window_end": "Drift window end",
    "window_first_part": "First part in drift window", "window_last_part": "Last part in drift window",
    "parts_in_window": "Parts inspected in drift window", "station_rejects": "Station rejects in drift window",
    "confirmed_real_defects": "Station rejects confirmed as real defects by the operator",
    "false_alarms": "Station rejects labelled false alarm by the operator",
    "suspect_pass_parts": "Parts that passed inspection in drift window (suspect, may have shipped)",
    "defect_types_seen": "Defect types of the confirmed real-defect rejects (count)",
    "defect_types_not_seen": "Defect types of this part not seen in the drift window",
    "confirmed_reject_parts": "Confirmed real-defect reject parts in drift window",
    "leading_signal": "Leading sensor signal", "quiet_sensors": "Sensors with no related change",
    "leading_signal_baseline": "Leading signal baseline value",
    "leading_signal_onset": "Vibration onset time", "onset_part": "Part at vibration onset",
    "lead_time_min": "Minutes from vibration onset to drift window start",
    "onset_to_alert_min": "Minutes from vibration onset to drift alert",
    "correlation_r": "Correlation r between leading signal and anomaly score in drift window",
    "score_baseline": "Anomaly-score baseline (mean score of good parts)",
    "drift_limit": "Drift alert limit (rolling mean of anomaly scores of passed parts)",
    "reject_threshold": "Station reject threshold (anomaly score)",
    "alert_time": "Drift alert time", "alert_part": "Part at drift alert",
    "first_confirmed_reject_time": "First confirmed reject time",
    "first_confirmed_reject_part": "First confirmed reject part",
    "alert_to_first_reject_min": "Minutes from drift alert to first confirmed reject",
}
HIDDEN = {"date_iso"}


def prompt_facts(brief: dict) -> str:
    """FACTS block for the prompt: labelled lines, a glossary and what we do not know."""
    sig = brief.get("leading_signal", "none")
    lines = []
    for k, v in brief.items():
        if k in HIDDEN or v is None:
            continue
        label = LABELS.get(k, k)
        if sig != "vib_rms":
            label = label.replace("Vibration onset", "Leading-signal onset").replace("vibration onset",
                                                                                     "leading-signal onset")
        if isinstance(v, dict):
            v = ", ".join(f"{t} ×{n}" for t, n in v.items()) or "none"
        elif isinstance(v, list):
            v = ", ".join(map(str, v)) or "none"
        lines.append(f"- {label}: {v}")
    onset = ("vibration onset = when vib_rms left its baseline" if sig == "vib_rms"
             else f"leading-signal onset = when {sig} left its baseline")
    glossary = [
        "drift alert = anomaly-score drift alert (not a vibration alert)",
        onset,
        "first confirmed reject = first station reject labelled real_defect by the operator",
        "drift window = the period when anomaly scores of passed parts drifted upward",
        f"r is the correlation between {sig} and the anomaly score, not a score of {sig}",
        "the missing hold rule explains why parts in the drift window were not held after the alert, "
        "not why the alert happened",
        "describe the machine (fixture, clamp, tooling) as the vibration source, not the part",
    ]
    unknown = ["We do NOT know when the parts reached the customer, or how many shipped. "
               "Do not state or estimate it."]
    return ("FACTS (from the plant's quality ledger):\n" + "\n".join(lines)
            + "\n\nGLOSSARY:\n" + "\n".join(f"- {g}" for g in glossary)
            + "\n\nNOT KNOWN:\n" + "\n".join(f"- {u}" for u in unknown))


# --- past 8D retrieval --------------------------------------------------------

def _front_matter(text: str) -> tuple[dict, str]:
    m = re.match(r"---\s*\n(.*?)\n---\s*\n(.*)", text, re.DOTALL)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, m.group(2).strip()


def _stems(text: str) -> set[str]:
    """Crude stems: first 5 letters of each word of 4+ letters (thread/threads, damage/damaged)."""
    return {w[:5] for w in re.findall(r"[a-z]+", text.lower()) if len(w) >= 4}


def load_kb(kb_dir: Path = KB_DIR) -> list[dict]:
    cases = []
    for p in sorted(kb_dir.glob("8D-*.md")):
        meta, body = _front_matter(p.read_text(encoding="utf-8"))
        if "id" in meta:
            cases.append({**meta, "body": body, "file": p.name})
    return cases


def retrieve_past_8d(signal: str | None, defect: str, k: int = 2, kb_dir: Path = KB_DIR) -> list[dict]:
    """Past 8Ds with the same leading signal, ranked by defect-word overlap. At most k."""
    sig = signal or "none"
    want = _stems(defect)
    hits = [dict(c, overlap=len(want & _stems(c.get("defect", ""))))
            for c in load_kb(kb_dir) if c.get("leading_signal") == sig]
    hits.sort(key=lambda c: (-c["overlap"], c["id"]))
    return hits[:k]
