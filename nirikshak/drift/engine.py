"""Drift engine: rolling trend of PASS scores + leading-sensor detection.

Plain statistics only (no LLM). Steps:
  1. Baseline = mean / std of the first `baseline_n` PASS scores (the "known good" period).
  2. Rolling mean of PASS scores over `window` parts. An alert is raised when the rolling mean
     stays above  baseline + k_sigma * std / sqrt(window)  for `persist` consecutive PASS parts.
  3. The drift window:
       window_start = start of the forward-CUSUM run on standardised PASS scores containing the alert,
       window_end   = end of the backward-CUSUM run on standardised scores (the rolling mean lags).
  4. Leading signal: each sensor (vib_rms, current_a, temp_c) is tested for a change with a
     two-sided CUSUM against its own baseline; its onset is located with the same hinge fit.
     A sensor that changed, correlates with score inside the window (|r| >= min_corr), and whose
     onset lies before window_start is a leading signal; the earliest one is reported.

Reads parts through SQL on the ledger, with each part's current operator label (latest
row in the `labels` table) attached as `operator_label`. Detection itself uses only
scores and sensors; labels are reported in the alert description. Refuses to run if
verify_chain() fails, since alerts must rest on untampered evidence.

Run:  python -m nirikshak.drift.engine --db outputs/ledger.db --png outputs/drift.png
"""
from __future__ import annotations

import argparse
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from nirikshak.ledger import append_alert, connect, verify_chain

SENSORS = ("vib_rms", "current_a", "temp_c")


@dataclass
class DriftConfig:
    window: int = 20            # rolling window, in PASS parts
    baseline_n: int = 100       # first N PASS parts define "normal"
    k_sigma: float = 4.0        # alert threshold in units of the rolling-mean standard error
    persist: int = 3            # consecutive points above threshold before alerting
    cusum_k: float = 0.5        # CUSUM slack (in baseline std units)
    cusum_h: float = 8.0        # CUSUM decision limit for sensor change detection
    lookback_min: float = 30.0  # how far before window_start to look for a leading sensor
    min_corr: float = 0.5       # |r| with score (inside the window) needed to call a sensor related
    corr_bin_min: float = 5.0   # r is computed on non-overlapping bin means of this many minutes
    sensors: tuple[str, ...] = SENSORS


@dataclass
class DriftResult:
    alerts: list[dict]
    baseline_mean: float
    baseline_sd: float
    threshold: float
    pass_ts: list[str]
    pass_scores: np.ndarray
    rolling: np.ndarray          # NaN for the first window-1 points
    sensor_onsets: list[dict] = field(default_factory=list)  # one entry per alert per sensor


# ---------------------------------------------------------------- helpers

def load_parts(conn: sqlite3.Connection) -> list[dict]:
    """Time-ordered parts, each with its current operator label (or None)."""
    cur = conn.execute(
        """
        SELECT p.part_id, p.lot_id, p.ts, p.score, p.verdict, p.vib_rms, p.current_a, p.temp_c,
               (SELECT l.label FROM labels l WHERE l.part_id = p.part_id
                ORDER BY l.seq DESC LIMIT 1) AS operator_label
        FROM parts p ORDER BY p.ts, p.seq
        """
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def rolling_mean(x: np.ndarray, window: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) < window:
        return out
    c = np.cumsum(np.insert(np.asarray(x, dtype=float), 0, 0.0))
    out[window - 1:] = (c[window:] - c[:-window]) / window
    return out


def cusum(z: np.ndarray, k: float) -> np.ndarray:
    """One-sided upper CUSUM: S_i = max(0, S_{i-1} + z_i - k)."""
    s = np.zeros(len(z))
    acc = 0.0
    for i, v in enumerate(z):
        acc = max(0.0, acc + v - k)
        s[i] = acc
    return s


def changepoint_before(s: np.ndarray, idx: int) -> int:
    """First index of the CUSUM run that contains `idx` (i.e. one past the last zero at or before idx)."""
    j = idx
    while j >= 0 and s[j] > 0:
        j -= 1
    return min(j + 1, idx)


def hinge_onset(t: np.ndarray, y: np.ndarray, mu: float, min_tail: int = 5) -> int:
    """Change-point of a ramp: least-squares fit of  y = mu + b * max(0, t - t0)  over candidate t0.

    `mu` is the known baseline level. Returns the index of the best t0.
    """
    d = np.asarray(y, dtype=float) - mu
    best_i, best_sse = 0, np.inf
    for i in range(0, max(1, len(t) - min_tail)):
        h = np.maximum(0.0, t - t[i])
        hh = float(h @ h)
        if hh == 0:
            continue
        b = max(0.0, float(h @ d) / hh)   # drift goes away from baseline in the tested direction
        sse = float(((d - b * h) ** 2).sum())
        if sse < best_sse:
            best_i, best_sse = i, sse
    return best_i


def _tmin(ts: list[str]) -> np.ndarray:
    t0 = datetime.fromisoformat(ts[0])
    return np.array([(datetime.fromisoformat(t) - t0).total_seconds() / 60.0 for t in ts])


def _minutes(a: str, b: str) -> float:
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60.0


def _pearson(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) < 3 or np.std(a) == 0 or np.std(b) == 0:
        return float("nan")
    return float(np.corrcoef(a, b)[0, 1])


def _binned_pearson(ts: list[str], a: np.ndarray, b: np.ndarray, bin_min: float) -> float:
    """Pearson r between per-bin means of a and b, bins = non-overlapping `bin_min`-minute slots.

    Each part's score comes from one image, so per-part r is dominated by image-to-image noise;
    bin means compare the trends. Non-overlapping bins avoid the inflated r of rolling means.
    """
    if len(ts) < 3:
        return float("nan")
    bins = (_tmin(ts) // bin_min).astype(int)
    keys = np.unique(bins)
    return _pearson(np.array([a[bins == k].mean() for k in keys]), np.array([b[bins == k].mean() for k in keys]))


# ---------------------------------------------------------------- core

def _excursions(roll: np.ndarray, thr: float, persist: int) -> list[tuple[int, int]]:
    """(alert_idx, last_idx_above) for each sustained run of roll > thr."""
    above = np.nan_to_num(roll, nan=-np.inf) > thr
    runs, i, n = [], 0, len(roll)
    while i < n:
        if above[i]:
            j = i
            while j + 1 < n and above[j + 1]:
                j += 1
            if j - i + 1 >= persist:
                runs.append((i + persist - 1, j))
            i = j + 1
        else:
            i += 1
    return runs


def _sensor_onset(parts: list[dict], sensor: str, cfg: DriftConfig, t_from: str, t_to: str,
                  w_start: str, w_end: str, fit_to: str | None = None) -> dict:
    """Has this sensor changed inside [t_from, t_to], when, and does it track the score?

    Change test: two-sided CUSUM against the sensor's own baseline (first `baseline_n` parts).
    Onset: hinge fit over [t_from, fit_to] (default t_to). Fitting only up to the alert keeps
    the post-fix recovery at the end of the window from dragging the fitted onset earlier.
    Correlation: Pearson r with score over [w_start, w_end], on `corr_bin_min`-minute bin means.
    """
    fit_to = fit_to or t_to
    vals = np.array([np.nan if p[sensor] is None else p[sensor] for p in parts], dtype=float)
    ts = [p["ts"] for p in parts]
    base = vals[: cfg.baseline_n]
    base = base[~np.isnan(base)]
    mu, sd = float(np.mean(base)), float(np.std(base, ddof=1)) or 1e-9
    z = np.nan_to_num((vals - mu) / sd)
    in_range = np.array([t_from <= t <= t_to for t in ts])
    in_win = np.array([w_start <= t <= w_end for t in ts]) & ~np.isnan(vals)
    corr = _binned_pearson([t for t, w in zip(ts, in_win) if w], vals[in_win],
                           np.array([p["score"] for p in parts])[in_win], cfg.corr_bin_min)
    out = {"sensor": sensor, "direction": None, "onset_ts": None, "detect_ts": None,
           "baseline_mean": mu, "baseline_sd": sd, "corr": corr}
    best_detect = None
    for direction, sign in (("up", 1.0), ("down", -1.0)):
        hits = np.where(in_range & (cusum(sign * z, cfg.cusum_k) > cfg.cusum_h))[0]
        if len(hits) and (best_detect is None or hits[0] < best_detect[1]):
            best_detect = (direction, int(hits[0]), sign)
    if best_detect is None:
        return out
    direction, hit, sign = best_detect
    seg = np.where(in_range & ~np.isnan(vals) & np.array([t <= fit_to for t in ts]))[0]
    seg_ts = [ts[i] for i in seg]
    onset = seg[hinge_onset(_tmin(seg_ts), sign * vals[seg], sign * mu)]
    out.update(direction=direction, onset_ts=ts[onset], detect_ts=ts[hit])
    return out


def detect_drift(parts: list[dict], cfg: DriftConfig = DriftConfig()) -> DriftResult:
    """Pure function: takes time-ordered part rows, returns alerts (not yet written)."""
    pass_rows = [p for p in parts if p["verdict"] == "PASS"]
    if len(pass_rows) < cfg.baseline_n + cfg.window:
        raise ValueError(f"need at least {cfg.baseline_n + cfg.window} PASS parts, got {len(pass_rows)}")
    scores = np.array([p["score"] for p in pass_rows], dtype=float)
    pts = [p["ts"] for p in pass_rows]
    mu =float(np.mean(scores[: cfg.baseline_n]))
    sd = float(np.std(scores[: cfg.baseline_n], ddof=1))
    thr = mu + cfg.k_sigma * sd / math.sqrt(cfg.window)
    roll = rolling_mean(scores, cfg.window)
    z = (scores - mu) / sd
    s_fwd = cusum(z, cfg.cusum_k)
    s_bwd = cusum(z[::-1], cfg.cusum_k)[::-1]   # backward CUSUM, for the end of the drift

    alerts, onsets = [], []
    for alert_i, last_above in _excursions(roll, thr, cfg.persist):
        # --- end of the drift window
        still_active = last_above == len(scores) - 1
        end_i = last_above
        if not still_active and s_bwd[alert_i] > 0:
            # The rolling mean lags the recovery. The backward CUSUM run covering the alert point
            # began (in reverse time) at the last elevated part: walk forward to the end of that run.
            end_i = alert_i
            while end_i + 1 < len(scores) and s_bwd[end_i + 1] > 0:
                end_i += 1
        # --- start of the drift window: start of the forward-CUSUM run on PASS scores that
        # contains the alert. (A hinge fit over the whole window was 6-31 min early on real
        # model scores: false rejects, a plateau and defect scores bend the fitted ramp.)
        start_i = changepoint_before(s_fwd, alert_i)
        w_start = pts[start_i]
        a_ts = pts[alert_i]
        # end_i indexes PASS parts; REJECTs right after the last elevated PASS belong to the window too,
        # so extend it to the last part (of any verdict) before the next PASS part.
        if end_i + 1 < len(pts):
            w_end = max(p["ts"] for p in parts if p["ts"] < pts[end_i + 1])
        else:
            w_end = parts[-1]["ts"]

        win_rows = [p for p in parts if w_start <= p["ts"] <= w_end]
        rejects = [p["part_id"] for p in win_rows if p["verdict"] == "REJECT"]
        confirmed = sum(p.get("operator_label") == "real_defect" for p in win_rows
                        if p["verdict"] == "REJECT")
        false_alarms = sum(p.get("operator_label") == "false_alarm" for p in win_rows
                           if p["verdict"] == "REJECT")
        lot_counts: dict[str, int] = {}
        for p in win_rows:
            lot_counts[p["lot_id"]] = lot_counts.get(p["lot_id"], 0) + 1
        lot_id = max(lot_counts, key=lot_counts.get)

        # --- leading signal: changed, tracks the score, and changed before the score did
        t_ws = datetime.fromisoformat(w_start)
        look_from = min((p["ts"] for p in parts
                         if (t_ws - datetime.fromisoformat(p["ts"])).total_seconds() / 60 <= cfg.lookback_min),
                        default=parts[0]["ts"])
        sens = [_sensor_onset(parts, s, cfg, look_from, w_end, w_start, w_end, fit_to=a_ts) for s in cfg.sensors]
        for o in sens:
            o["alert_ts"] = a_ts
            o["related"] = bool(o["onset_ts"]) and abs(o["corr"]) >= cfg.min_corr
        onsets.extend(sens)
        leaders = sorted((o for o in sens if o["related"] and o["onset_ts"] < w_start),
                         key=lambda o: o["onset_ts"])
        if leaders:
            lead = leaders[0]
            lead_min, r, leading_signal = _minutes(lead["onset_ts"], w_start), lead["corr"], lead["sensor"]
            lead_txt = (f"Leading signal {lead['sensor']} started rising{'' if lead['direction'] == 'up' else ' (falling)'}"
                        f" at {lead['onset_ts']}, {lead_min:.1f} min before the score drift "
                        f"(baseline {lead['baseline_mean']:.2f}); correlation with score in window r={r:.2f}.")
        else:
            lead_min, r, leading_signal = None, None, "none"
            lead_txt = "No sensor changed before the score drift."
        normal = [o["sensor"] for o in sens if not o["related"]]
        desc = (f"PASS-score rolling mean (n={cfg.window}) rose above {thr:.3f} "
                f"(baseline {mu:.3f} +/- {sd:.3f}) at {a_ts}. "
                f"Drift window {w_start} to {w_end}{' (still active)' if still_active else ''}; "
                f"{len(win_rows)} parts, {len(rejects)} REJECT ({confirmed} confirmed real_defect, "
                f"{false_alarms} false_alarm by operator). {lead_txt}"
                + (f" No related change in: {', '.join(normal)}." if normal else ""))
        alerts.append({
            "ts": a_ts, "lot_id": lot_id, "window_start": w_start, "window_end": w_end,
            "leading_signal": leading_signal, "description": desc,
            # extra fields for callers/tests; not stored as columns
            "lead_min": lead_min, "corr": r, "still_active": still_active,
            "n_parts": len(win_rows), "reject_ids": rejects,
            "n_confirmed": confirmed, "n_false_alarm": false_alarms,
            "alert_idx": alert_i, "start_idx": start_i, "end_idx": end_i,
        })
    return DriftResult(alerts=alerts, baseline_mean=mu, baseline_sd=sd, threshold=thr,
                       pass_ts=pts, pass_scores=scores, rolling=roll, sensor_onsets=onsets)


def run(conn: sqlite3.Connection, cfg: DriftConfig = DriftConfig()) -> DriftResult:
    """Detect drift on the ledger and write new alerts to the `alerts` table.

    Raises RuntimeError if the ledger's hash chains do not verify.
    """
    report = verify_chain(conn)
    if not report:
        raise RuntimeError(f"ledger failed verify_chain, refusing to raise alerts: {report}")
    result = detect_drift(load_parts(conn), cfg)
    for a in result.alerts:
        dup = conn.execute("SELECT alert_id FROM alerts WHERE window_start = ? AND leading_signal = ?",
                           (a["window_start"], a["leading_signal"])).fetchone()
        if dup:
            a["alert_id"] = dup[0]
            continue
        a["alert_id"] = append_alert(conn, **{k: a[k] for k in (
            "ts", "lot_id", "window_start", "window_end", "leading_signal", "description")})
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="outputs/ledger.db")
    ap.add_argument("--png", default="outputs/drift.png")
    args = ap.parse_args()
    conn = connect(args.db)
    res = run(conn)
    print(f"baseline {res.baseline_mean:.4f} +/- {res.baseline_sd:.4f}, threshold {res.threshold:.4f}")
    for a in res.alerts:
        print(f"[{a['alert_id']}] lot={a['lot_id']} alert_ts={a['ts']} window={a['window_start']} -> "
              f"{a['window_end']} leading={a['leading_signal']}")
        print("   ", a["description"])
    if not res.alerts:
        print("no drift detected")
    if args.png:
        from nirikshak.drift.plot import plot_drift
        from nirikshak.inspect.recipe import load_recipe
        recipes = [r[0] for r in conn.execute("SELECT DISTINCT recipe FROM parts")]
        reject_thr = load_recipe(recipes[0])["threshold"] if len(recipes) == 1 else None
        print("chart:", plot_drift(load_parts(conn), res, args.png, reject_threshold=reject_thr))


if __name__ == "__main__":
    main()
