"""Deterministic sample shift data for Lot 47, used until the real simulator,
ledger and drift engine exist.

Everything here is plain Python/NumPy. The numbers are synthetic (fixed seed)
and are labelled as sample data wherever they are shown.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

LOT_ID = "L47"
RECIPE = "metal_nut_v1"
THRESHOLD = 0.50          # anomaly score above this -> REJECT
N_PARTS = 320
SHIFT_START = datetime(2026, 11, 26, 14, 0, 0)   # Shift B, IST
CYCLE_S = 60

# Injected process fault (sample only): fixture clamp wear starts here.
_VIB_ONSET = 120          # vibration starts rising (leading signal)
_SCORE_ONSET = 140        # anomaly scores start creeping up
_LINE_STOP = 272          # tool change, process back to normal

# The three parts the OEM found cracked: they passed, just under threshold.
ESCAPED_PARTS = {213: 0.47, 231: 0.48, 248: 0.49}


def part_id(i: int) -> str:
    return f"{LOT_ID}-{i:04d}"


def make_shift() -> pd.DataFrame:
    """One shift of inspected parts for lot L47 with an injected drift."""
    rng = np.random.default_rng(47)
    idx = np.arange(1, N_PARTS + 1)

    def ramp(onset, stop, top):
        r = np.clip((idx - onset) / (stop - onset), 0, 1) * top
        r[idx >= _LINE_STOP] = 0
        return r

    score = rng.normal(0.18, 0.035, N_PARTS) + ramp(_SCORE_ONSET, 262, 0.30)
    score = np.clip(score, 0.02, 0.99)
    vib = rng.normal(1.20, 0.06, N_PARTS) + ramp(_VIB_ONSET, 240, 1.35)
    current = rng.normal(4.10, 0.05, N_PARTS) + ramp(_SCORE_ONSET, 262, 0.25)
    temp = rng.normal(48.0, 0.4, N_PARTS) + ramp(_SCORE_ONSET + 20, 270, 6.0)

    for i, s in ESCAPED_PARTS.items():
        score[i - 1] = s

    ts = [SHIFT_START + timedelta(seconds=int(CYCLE_S * (i - 1))) for i in idx]
    df = pd.DataFrame({
        "part_id": [part_id(i) for i in idx],
        "lot_id": LOT_ID,
        "recipe": RECIPE,
        "ts": [t.isoformat() for t in ts],
        "shift": "B",
        "score": score.round(3),
        "vib_rms": vib.round(3),
        "current_a": current.round(3),
        "temp_c": temp.round(2),
    })
    df["verdict"] = np.where(df["score"] > THRESHOLD, "REJECT", "PASS")
    df["image_sha256"] = [hashlib.sha256(p.encode()).hexdigest() for p in df["part_id"]]
    df["heatmap_path"] = None
    df["operator_label"] = None
    return df


def drift_analysis(df: pd.DataFrame, window: int = 20) -> dict:
    """Stand-in for nirikshak/drift/engine.py: rolling mean of PASS scores,
    baseline from the first 100 parts, alert at baseline + 4 sigma."""
    passes = df[df["verdict"] == "PASS"].copy()
    passes["roll"] = passes["score"].rolling(window, min_periods=window).mean()
    base = passes.iloc[:100]
    b_mean, b_std = base["score"].mean(), base["roll"].std()
    limit = b_mean + 4 * b_std
    over = passes[passes["roll"] > limit]

    vib_base = df.iloc[:100]["vib_rms"]
    vib_roll = df["vib_rms"].rolling(window, min_periods=window).mean()
    vib_limit = vib_base.mean() + 4 * vib_roll.iloc[:100].std()
    vib_over = df[vib_roll > vib_limit]

    first_reject = df[df["verdict"] == "REJECT"].iloc[0]
    alert = over.iloc[0]
    # Window starts where the rolling trend first left baseline (2 sigma).
    start = passes[(passes.index < alert.name) & (passes["roll"] <= b_mean + 2 * b_std)].iloc[-1]
    return {
        "rolling": passes[["part_id", "ts", "score", "roll"]],
        "vib_roll": vib_roll,
        "baseline_mean": round(float(b_mean), 3),
        "limit": round(float(limit), 3),
        "alert_part": alert["part_id"], "alert_ts": alert["ts"],
        "window_start_part": start["part_id"], "window_start": start["ts"],
        "window_end_part": over.iloc[-1]["part_id"], "window_end": over.iloc[-1]["ts"],
        "first_reject_part": first_reject["part_id"], "first_reject_ts": first_reject["ts"],
        "vib_alert_part": vib_over.iloc[0]["part_id"], "vib_alert_ts": vib_over.iloc[0]["ts"],
        "vib_baseline": round(float(vib_base.mean()), 2),
    }


# --- Minimal hash chain over the sample rows --------------------------------
# Replaced by nirikshak/ledger/hashchain.py once that module lands.
_CHAIN_FIELDS = ["part_id", "lot_id", "recipe", "ts", "shift", "image_sha256", "score",
                 "verdict", "heatmap_path", "vib_rms", "current_a", "temp_c", "operator_label"]


def _row_hash(row: dict, prev_hash: str) -> str:
    payload = json.dumps({k: row[k] for k in _CHAIN_FIELDS}, sort_keys=True,
                         separators=(",", ":"), default=str)
    return hashlib.sha256((payload + prev_hash).encode()).hexdigest()


def chain(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    prev, prevs, hashes = "GENESIS", [], []
    for row in df.to_dict("records"):
        h = _row_hash(row, prev)
        prevs.append(prev)
        hashes.append(h)
        prev = h
    df["prev_hash"], df["row_hash"] = prevs, hashes
    return df


def verify(df: pd.DataFrame) -> tuple[bool, int, str | None]:
    """Returns (ok, rows_checked, first_bad_part_id)."""
    prev = "GENESIS"
    for n, row in enumerate(df.to_dict("records"), 1):
        if row["prev_hash"] != prev or _row_hash(row, prev) != row["row_hash"]:
            return False, n, row["part_id"]
        prev = row["row_hash"]
    return True, len(df), None
