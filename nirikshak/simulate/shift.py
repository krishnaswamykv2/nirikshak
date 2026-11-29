"""Shift simulator: replays real inspection results through the ledger API.

Every simulated part is one MVTec AD screw test image, sampled with replacement, carrying
that image's real PatchCore score, SHA-256 and heatmap (from the screw recipe's score
snapshot, nirikshak/inspect/recipes/screw_scores.csv). The verdict uses the recipe's
reject threshold, so false rejects and misses happen at the model's measured rates.

  * lots L45..L48, one part every `cycle_s` seconds;
  * L45, L46, L48: good images only, drawn uniformly, so the station shows the model's real
    false-reject rate on good parts (operator labels those REJECTs false_alarm);
  * L47, a slow fault:
      1. the drift sensor (`drift_signal`, default vib_rms) starts ramping up `vib_onset_min`
         into the lot, by `vib_rise` / `temp_rise` / `current_rise`;
      2. `score_lag_min` later the PASS scores creep upward: good images are drawn from a
         window of the score-sorted good set that slides from the middle toward the top
         over `creep_full_min` minutes, then stays there to the end of the lot;
      3. `defect_lag_min` after that, defective images start appearing, with probability
         ramping to `defect_p_max` at the end of the lot, mostly thread_side / thread_top;
  * the other two sensors stay at their normal levels (noise only).

Sensor values are synthetic (no real sensors yet); scores, hashes and heatmaps are real.
Operator labels go to the separate, hash-chained `labels` table: each REJECT is reviewed
`label_delay_s` after capture and labelled real_defect (defective image) or false_alarm
(good image). Defective images that PASS are not labelled: nobody sees them; they are the
escapes the customer finds.

Run:  python -m nirikshak.simulate.shift --db outputs/ledger.db --fresh
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from nirikshak.inspect.recipe import load_recipe, load_scores
from nirikshak.ledger import append_label, append_part, connect, verify_chain

RECIPE = "screw"
THREAD_DEFECTS = ("thread_side", "thread_top")
DRIFT_SIGNALS = ("vib_rms", "temp_c", "current_a")


def _recipe_threshold() -> float:
    return float(load_recipe(RECIPE)["threshold"])


@dataclass
class SimConfig:
    n_parts: int = 500
    lots: tuple[str, ...] = ("L45", "L46", "L47", "L48")
    drift_lot: str | None = "L47"          # None = a clean shift with no drift
    recipe: str = RECIPE
    start: str = "2026-11-30T12:30:00"
    cycle_s: float = 30.0                  # one part every 30 s
    seed: int = 47
    threshold: float = field(default_factory=_recipe_threshold)   # score >= threshold -> REJECT
    # normal process sensors (synthetic)
    vib_mean: float = 1.80                 # mm/s RMS
    vib_sd: float = 0.12
    current_mean: float = 4.20             # A
    current_sd: float = 0.10
    temp_mean: float = 41.0                # deg C
    temp_sd: float = 0.6
    # injected fault inside drift_lot
    drift_signal: str = "vib_rms"          # sensor that leads the fault: vib_rms, temp_c or current_a
    vib_onset_min: float = 5.0             # minutes into the drift lot when the drift sensor starts rising
    score_lag_min: float = 10.0            # PASS-score creep starts this long after vibration
    defect_lag_min: float = 25.0           # defective images start this long after the creep
    vib_rise: float = 1.6                  # vib_rms added by the end of the drift lot (drift_signal vib_rms)
    temp_rise: float = 8.0                 # temp_c added by the end of the drift lot (drift_signal temp_c)
    current_rise: float = 1.3              # current_a added by the end of the drift lot (drift_signal current_a)
    creep_full_min: float = 10.0           # creep reaches its top this long after it starts, then holds
    creep_window: int = 10                 # good images drawn from this many neighbouring score ranks
    creep_top_q: float = 0.85              # creep window ends at this quantile of the good scores (2 of 10
                                           # images above threshold: about the measured 20% false-reject rate)
    defect_p_max: float = 0.6              # P(defective image) at the end of the drift lot
    defect_mix: dict[str, float] = field(default_factory=lambda: {
        "thread_side": 0.4, "thread_top": 0.4,
        "manipulated_front": 0.1, "scratch_head": 0.05, "scratch_neck": 0.05})
    # operator review of REJECTs (written to the `labels` table)
    label_delay_s: float = 120.0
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


def generate_parts(cfg: SimConfig | None = None) -> SimResult:
    """Generate the shift in memory (no DB). Deterministic for a given seed."""
    cfg = cfg or SimConfig()
    rng = np.random.default_rng(cfg.seed)
    images = load_scores(cfg.recipe)
    good = sorted((r for r in images if r["true_label"] == 0), key=lambda r: r["score"])
    by_type: dict[str, list[dict]] = {}
    for r in images:
        if r["true_label"] == 1:
            by_type.setdefault(r["defect_type"], []).append(r)

    n = cfg.n_parts
    idx = np.arange(n)
    per_lot = int(np.ceil(n / len(cfg.lots)))
    lot_of = [cfg.lots[min(i // per_lot, len(cfg.lots) - 1)] for i in idx]
    t0 = datetime.fromisoformat(cfg.start)
    times = [t0 + timedelta(seconds=float(i) * cfg.cycle_s) for i in idx]

    vib_ramp = creep_ramp = defect_ramp = np.zeros(n)
    truth: dict = {"drift_lot": cfg.drift_lot, "threshold": cfg.threshold, "drift_signal": cfg.drift_signal}
    if cfg.drift_lot is not None:
        lot_idx = [i for i in idx if lot_of[i] == cfg.drift_lot]
        lot_first, lot_last = lot_idx[0], lot_idx[-1]
        ppm = 60.0 / cfg.cycle_s
        vib_start = lot_first + int(round(cfg.vib_onset_min * ppm))
        creep_start = vib_start + int(round(cfg.score_lag_min * ppm))
        defect_start = creep_start + int(round(cfg.defect_lag_min * ppm))
        vib_ramp = _ramp(idx, vib_start, lot_last)
        creep_full = creep_start + int(round(cfg.creep_full_min * ppm))
        creep_ramp = np.where((idx > creep_full) & (idx <= lot_last), 1.0, _ramp(idx, creep_start, creep_full))
        defect_ramp = _ramp(idx, defect_start, lot_last)
        truth.update(
            vib_onset_ts=times[vib_start].isoformat(), score_onset_ts=times[creep_start].isoformat(),
            defect_onset_ts=times[defect_start].isoformat(), drift_end_ts=times[lot_last].isoformat(),
            vib_onset_idx=int(vib_start), score_onset_idx=int(creep_start),
            defect_onset_idx=int(defect_start), drift_end_idx=int(lot_last),
        )

    # creep: window of `w` score-ranked good images, sliding from the middle to just below creep_top_q
    w = min(cfg.creep_window, len(good))
    lo_start = (len(good) - w) // 2
    lo_end = max(lo_start, int(round(cfg.creep_top_q * len(good))) - w)
    mix_types = [t for t in cfg.defect_mix if t in by_type]
    mix_p = np.array([cfg.defect_mix[t] for t in mix_types])
    mix_p = mix_p / mix_p.sum()

    if cfg.drift_signal not in DRIFT_SIGNALS:
        raise ValueError(f"drift_signal must be one of {DRIFT_SIGNALS}, got {cfg.drift_signal!r}")
    rise = {"vib_rms": cfg.vib_rise, "temp_c": cfg.temp_rise, "current_a": cfg.current_rise}
    ramp = {s: (vib_ramp if s == cfg.drift_signal else np.zeros(n)) for s in DRIFT_SIGNALS}
    # Same draw order as before for every drift_signal, so a seed gives the same noise.
    vib = rng.normal(cfg.vib_mean, cfg.vib_sd, n) + rise["vib_rms"] * ramp["vib_rms"]
    current = rng.normal(cfg.current_mean, cfg.current_sd, n) + rise["current_a"] * ramp["current_a"]
    temp = rng.normal(cfg.temp_mean, cfg.temp_sd, n) + rise["temp_c"] * ramp["temp_c"]

    parts, labels, escapes = [], [], []
    counters: dict[str, int] = {}
    for i in idx:
        lot = lot_of[i]
        counters[lot] = counters.get(lot, 0) + 1
        part_id = f"{lot}-{counters[lot]:04d}"
        if rng.random() < cfg.defect_p_max * defect_ramp[i]:
            dtype = str(rng.choice(mix_types, p=mix_p))
            img = by_type[dtype][rng.integers(len(by_type[dtype]))]
        elif creep_ramp[i] > 0:
            lo = lo_start + int(round(creep_ramp[i] * (lo_end - lo_start)))
            img = good[lo + rng.integers(w)]
        else:
            img = good[rng.integers(len(good))]
        verdict = "REJECT" if img["score"] >= cfg.threshold else "PASS"
        parts.append({
            "part_id": part_id,
            "lot_id": lot,
            "recipe": cfg.recipe,
            "ts": times[i].isoformat(),
            "shift": shift_of(times[i]),
            "image_sha256": img["image_sha256"],
            "image_path": img["image_path"],
            "score": img["score"],
            "verdict": verdict,
            "heatmap_path": img["heatmap_path"],
            "vib_rms": round(float(vib[i]), 3),
            "current_a": round(float(current[i]), 3),
            "temp_c": round(float(temp[i]), 2),
        })
        if verdict == "REJECT":
            labels.append({
                "part_id": part_id,
                "label": "real_defect" if img["true_label"] == 1 else "false_alarm",
                "labelled_by": cfg.operator,
                "ts": (times[i] + timedelta(seconds=cfg.label_delay_s)).isoformat(),
            })
        elif img["true_label"] == 1:
            escapes.append({"part_id": part_id, "defect_type": img["defect_type"], "score": img["score"]})
    truth["escapes"] = escapes          # defective images that passed (simulator-only knowledge)
    return SimResult(parts=parts, truth=truth, labels=labels)


def simulate_shift(conn, cfg: SimConfig | None = None) -> SimResult:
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
    rej = [p for p in res.parts if p["verdict"] == "REJECT"]
    n_fa = sum(lab["label"] == "false_alarm" for lab in res.labels)
    print(f"wrote {len(res.parts)} parts to {args.db}: {len(rej)} REJECT "
          f"({len(rej) - n_fa} real_defect, {n_fa} false_alarm), threshold {cfg.threshold:.4f}")
    for lot in cfg.lots:
        lp = [p for p in res.parts if p["lot_id"] == lot]
        lr = [p for p in lp if p["verdict"] == "REJECT"]
        print(f"  {lot}: {len(lp)} parts, {len(lr)} REJECT, mean PASS score "
              f"{np.mean([p['score'] for p in lp if p['verdict'] == 'PASS']):.3f}")
    print("ground truth:", {k: v for k, v in res.truth.items() if k != "escapes"})
    print("escapes (defective, PASSED):", res.truth["escapes"])
    print("verify_chain:", verify_chain(conn))


if __name__ == "__main__":
    main()
