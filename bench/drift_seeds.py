"""Drift-engine benchmark over simulator seeds: full flow per seed on a fresh ledger.

For each seed: simulate_shift -> verify_chain -> drift engine run() (writes alerts), with the
default SimConfig and DriftConfig. Records the L47 alert, the first operator-confirmed
real_defect REJECT, the leading signal and its lead, and any alert on L45/L46/L48 (false).

Run:  python -m bench.drift_seeds --seeds 1-10 --out bench/drift_seeds.csv
"""
from __future__ import annotations

import argparse
import csv
import statistics
import tempfile
from datetime import datetime
from pathlib import Path

from nirikshak.drift.engine import load_parts, run
from nirikshak.ledger import connect, verify_chain
from nirikshak.simulate.shift import SimConfig, simulate_shift

FIELDS = ["seed", "chain_ok", "n_alerts", "alert_ts", "first_real_defect_ts", "alert_before_first_defect",
          "warning_min", "leading_signal", "leading_found", "lead_min", "window_start", "window_end",
          "true_vib_onset_ts", "true_score_onset_ts", "false_alerts", "false_alert_lots"]


def _min(a: str, b: str) -> float:
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60


def bench_seed(seed: int, db: Path) -> dict:
    conn = connect(db)
    try:
        sim = simulate_shift(conn, SimConfig(seed=seed))
        chain = verify_chain(conn)
        res = run(conn)
        parts = load_parts(conn)
    finally:
        conn.close()
    drift_lot = sim.truth["drift_lot"]
    real = [p["ts"] for p in parts if p["operator_label"] == "real_defect"]
    first_rd = min(real) if real else None
    hit = [a for a in res.alerts if a["lot_id"] == drift_lot]
    false = [a for a in res.alerts if a["lot_id"] != drift_lot]
    a = hit[0] if hit else None
    return {
        "seed": seed, "chain_ok": chain.ok, "n_alerts": len(res.alerts),
        "alert_ts": a["ts"] if a else "",
        "first_real_defect_ts": first_rd or "",
        "alert_before_first_defect": bool(a and first_rd and a["ts"] < first_rd),
        "warning_min": round(_min(a["ts"], first_rd), 1) if a and first_rd else "",
        "leading_signal": a["leading_signal"] if a else "",
        "leading_found": bool(a and a["leading_signal"] != "none"),
        "lead_min": round(a["lead_min"], 1) if a and a["lead_min"] is not None else "",
        "window_start": a["window_start"] if a else "", "window_end": a["window_end"] if a else "",
        "true_vib_onset_ts": sim.truth["vib_onset_ts"], "true_score_onset_ts": sim.truth["score_onset_ts"],
        "false_alerts": len(false), "false_alert_lots": ";".join(f"{x['lot_id']}@{x['ts']}" for x in false),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", default="1-10", help="range like 1-10")
    ap.add_argument("--out", default="bench/drift_seeds.csv")
    args = ap.parse_args()
    lo, hi = (int(x) for x in args.seeds.split("-"))
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for seed in range(lo, hi + 1):
            rows.append(bench_seed(seed, Path(tmp) / f"ledger_{seed}.db"))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    hhmm = lambda ts: ts[11:19] if ts else "-"
    print(f"{'seed':>4} {'chain':>5} {'alert':>8} {'1st real_defect':>15} {'warn':>6} {'leading':>8} "
          f"{'lead':>5} {'false alerts L45/46/48':>22}")
    for r in rows:
        print(f"{r['seed']:>4} {str(r['chain_ok']):>5} {hhmm(r['alert_ts']):>8} {hhmm(r['first_real_defect_ts']):>15} "
              f"{str(r['warning_min']):>6} {r['leading_signal'] or '-':>8} {str(r['lead_min']) or '-':>5} "
              f"{r['false_alerts']:>22}")
    n = len(rows)
    before = sum(r["alert_before_first_defect"] for r in rows)
    found = [r for r in rows if r["leading_found"]]
    leads = [r["lead_min"] for r in found]
    warns = [r["warning_min"] for r in rows if r["warning_min"] != ""]
    print(f"\nchain ok in {sum(r['chain_ok'] for r in rows)}/{n} runs")
    print(f"L47 alert in {sum(bool(r['alert_ts']) for r in rows)}/{n} runs; "
          f"alert before first real defect in {before}/{n}")
    if warns:
        print(f"warning before first real defect: median {statistics.median(warns):.1f} min "
              f"(range {min(warns):.1f}-{max(warns):.1f})")
    print(f"leading signal found in {len(found)}/{n} runs "
          f"({', '.join(sorted({r['leading_signal'] for r in found})) or 'none'})")
    if leads:
        print(f"lead time: median {statistics.median(leads):.1f} min (range {min(leads):.1f}-{max(leads):.1f}); "
              f"true lead 10.0 min")
    print(f"false drift alerts on L45/L46/L48: {sum(r['false_alerts'] for r in rows)} "
          f"in {sum(r['false_alerts'] > 0 for r in rows)}/{n} runs")
    print("wrote", args.out)


if __name__ == "__main__":
    main()
