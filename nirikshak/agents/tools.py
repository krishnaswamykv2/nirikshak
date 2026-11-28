"""Plain-Python tools for the agents: the facts brief and past-8D retrieval. No LLM here."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from nirikshak import data_source as ds
from nirikshak.drift import engine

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
    return b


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
