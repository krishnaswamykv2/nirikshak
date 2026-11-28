"""Shift simulator: generates a production shift and writes every part through the ledger API.

The anomaly model is not trained yet, so anomaly scores are synthetic:
  * lots L45..L48, one part every `cycle_s` seconds;
  * in lot L47 a slow fault develops: vibration (vib_rms) starts ramping up first,
    then `score_lag_min` minutes later the anomaly scores start drifting upward;
  * motor current and temperature stay at their normal levels (noise only);
  * after L47 the fault is "fixed" and L48 is back to normal.

Every part goes through the real ledger API (`append_part`, hash-chained). Operator
labels are not part columns: the simulated operator reviews each REJECT
`label_delay_s` seconds after capture and the label is appended to the separate,
hash-chained `labels` table with `append_label`.

Run:  python -m nirikshak.simulate.shift --db outputs/ledger.db
"""
from __future__ import annotations

import argparse
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from nirikshak.ledger import append_label, append_part, connect, verify_chain


@dataclass
class SimConfig:
    n_parts: int = 500
    lots: tuple[str, ...] = ("L45", "L46", "L47", "L48")
    drift_lot: str | None = "L47"          # None = a clean shift with no drift
    recipe: str = "metal_nut"
    start: str = "2026-11-30T12:30:00"
    cycle_s: float = 30.0                  # one part every 30 s
    seed: int = 47
    threshold: float = 0.55                # score >= threshold -> REJECT
    # normal process
    score_mean: float = 0.30
    score_sd: float = 0.035
    vib_mean: float = 1.80                 # mm/s RMS
    vib_sd: float = 0.12
    current_mean: float = 4.20             # A
    current_sd: float = 0.10
    temp_mean: float = 41.0                # deg C
    temp_sd: float = 0.6
    # injected fault inside drift_lot
    vib_onset_min: float = 10.0            # minutes into the drift lot when vibration starts rising
    score_lag_min: float = 10.0            # score drift starts this many minutes after vibration
    vib_rise: float = 1.6                  # vib_rms added by the end of the drift lot
    score_rise: float = 0.32               # mean score added by the end of the drift lot
    # operator review of REJECTs (written to the `labels` table)
    label_delay_s: float = 120.0           # operator labels a REJECT this long after capture
    operator: str = "OP-SIM"


@dataclass
class SimResult:
    parts: list[dict]
    truth: dict = field(default_factory=dict)
    labels: list[dict] = field(default_factory=list)   # rows for the `labels` table


def shift_of(ts: datetime) -> str:
    """A 06-14, B 14-22, C 22-06."""
    if 6 <= ts.hour < 14:
        return "A"
    if 14 <= ts.hour < 22:
        return "B"
    return "C"


def _ramp(idx: np.ndarray, start: int, end: int) -> np.ndarray:
    """0 before `start`, linear to 1 at `end` (last index of the drift lot), 0 after."""
    r = np.zeros_like(idx, dtype=float)
    if end <= start:
        return r
    on = (idx >= start) & (idx <= end)
    r[on] = (idx[on] - start + 1) / (end - start + 1)
    return r


def generate_parts(cfg: SimConfig = SimConfig()) -> SimResult:
    """Generate the shift in memory (no DB). Deterministic for a given seed."""
    rng = np.random.default_rng(cfg.seed)
    n = cfg.n_parts
    idx = np.arange(n)
    per_lot = int(np.ceil(n / len(cfg.lots)))
    lot_of = [cfg.lots[min(i // per_lot, len(cfg.lots) - 1)] for i in idx]
    t0 = datetime.fromisoformat(cfg.start)
    times = [t0 + timedelta(seconds=float(i) * cfg.cycle_s) for i in idx]

    vib_ramp = np.zeros(n)
    score_ramp = np.zeros(n)
    truth: dict = {"drift_lot": cfg.drift_lot}
    if cfg.drift_lot is not None:
        lot_idx = [i for i in idx if lot_of[i] == cfg.drift_lot]
        lot_first, lot_last = lot_idx[0], lot_idx[-1]
        parts_per_min = 60.0 / cfg.cycle_s
        vib_start = lot_first + int(round(cfg.vib_onset_min * parts_per_min))
        score_start = vib_start + int(round(cfg.score_lag_min * parts_per_min))
        vib_ramp = _ramp(idx, vib_start, lot_last)
        score_ramp = _ramp(idx, score_start, lot_last)
        truth.update(
            vib_onset_ts=times[vib_start].isoformat(),
            score_onset_ts=times[score_start].isoformat(),
            drift_end_ts=times[lot_last].isoformat(),
            vib_onset_idx=int(vib_start),
            score_onset_idx=int(score_start),
            drift_end_idx=int(lot_last),
        )

    score = rng.normal(cfg.score_mean, cfg.score_sd, n) + cfg.score_rise * score_ramp
    score = np.clip(score, 0.0, 1.0)
    vib = rng.normal(cfg.vib_mean, cfg.vib_sd, n) + cfg.vib_rise * vib_ramp
    current = rng.normal(cfg.current_mean, cfg.current_sd, n)
    temp = rng.normal(cfg.temp_mean, cfg.temp_sd, n)

    parts = []
    counters: dict[str, int] = {}
    for i in idx:
        lot = lot_of[i]
        counters[lot] = counters.get(lot, 0) + 1
        part_id = f"{lot}-{counters[lot]:04d}"
        # stand-in for the captured image bytes until the camera / model exist
        image_sha = hashlib.sha256(f"{cfg.seed}:{part_id}:{score[i]:.6f}".encode()).hexdigest()
        s = round(float(score[i]), 4)
        parts.append({
            "part_id": part_id,
            "lot_id": lot,
            "recipe": cfg.recipe,
            "ts": times[i].isoformat(),
            "shift": shift_of(times[i]),
            "image_sha256": image_sha,
            "score": s,
            "verdict": "REJECT" if s >= cfg.threshold else "PASS",
            "heatmap_path": None,
            "vib_rms": round(float(vib[i]), 3),
            "current_a": round(float(current[i]), 3),
            "temp_c": round(float(temp[i]), 2),
        })
    # The injected fault is the only cause of REJECTs here, so the operator confirms each one.
    labels = [
        {
            "part_id": p["part_id"],
            "label": "real_defect",
            "labelled_by": cfg.operator,
            "ts": (datetime.fromisoformat(p["ts"]) + timedelta(seconds=cfg.label_delay_s)).isoformat(),
        }
        for p in parts if p["verdict"] == "REJECT"
    ]
    return SimResult(parts=parts, truth=truth, labels=labels)


def simulate_shift(conn, cfg: SimConfig = SimConfig()) -> SimResult:
    """Generate the shift, append every part, then every operator label, to the ledger.

    Labels are appended in label-time order after all parts, so each label's part
    already exists (append_label checks this).
    """
    result = generate_parts(cfg)
    for p in result.parts:
        append_part(conn, **p)
    for lab in sorted(result.labels, key=lambda r: r["ts"]):
        append_label(conn, **lab)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="outputs/ledger.db")
    ap.add_argument("--fresh", action="store_true", help="delete the DB file first")
    ap.add_argument("--seed", type=int, default=SimConfig.seed)
    ap.add_argument("--no-drift", action="store_true")
    args = ap.parse_args()
    if args.fresh and Path(args.db).exists():
        Path(args.db).unlink()
    cfg = SimConfig(seed=args.seed, drift_lot=None if args.no_drift else "L47")
    conn = connect(args.db)
    res = simulate_shift(conn, cfg)
    rejects = sum(p["verdict"] == "REJECT" for p in res.parts)
    print(f"wrote {len(res.parts)} parts to {args.db} ({rejects} REJECT), "
          f"{len(res.labels)} operator labels")
    print("ground truth:", res.truth)
    print("verify_chain:", verify_chain(conn))


if __name__ == "__main__":
    main()
