"""The single place the dashboard gets its data from.

Backed by the real Quality Ledger (SQLite) and the drift engine:

    load_parts      -> SQL on `parts` (+ current label from `labels`)
    load_alerts     -> SQL on `alerts` (written by nirikshak/drift/engine.run)
    drift_summary   -> nirikshak/drift/engine.detect_drift on the ledger
    verify_ledger   -> nirikshak/ledger/hashchain.verify_chain()
    investigate     -> sample 8D JSON for the narrative template; every fact in it
                       (part IDs, drift window, leading signal, counts, chart) is
                       recomputed here from the ledger and the alert for the lot.
                       use_agents=True: nirikshak/agents (local Gemma via Ollama) writes
                       the narrative fields; falls back to a recorded run, then the template.

The database is NIRIKSHAK_DB if set, else outputs/ledger.db. Generated files
(drift chart, 8D PDF) go next to it. If the ledger is empty, ensure_ledger()
fills it with one simulated shift and runs the drift engine, so the dashboard
always has something to show.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from nirikshak.drift import engine
from nirikshak.ledger import connect, verify_chain
from nirikshak.report.render import render_8d_pdf
from nirikshak.simulate.shift import SimConfig, simulate_shift

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_8D = Path(__file__).parent / "report" / "samples" / "lot47_8d.json"

# Reject threshold of the inspection station: the recipe's F1-optimal threshold
# (verdict = REJECT when score >= threshold), as used by the simulator.
THRESHOLD = SimConfig().threshold
DATA_NOTE = ("Simulated shift replaying real PatchCore results on MVTec AD screw test images (scores, image "
             "hashes, heatmaps). Sensor readings and the drift scenario are synthetic. Ledger, drift engine "
             "and hash-chain checks are real.")
MAX_HEATMAPS = 6    # heatmaps shown in the 8D (confirmed real_defect rejects first)


# --- connection -------------------------------------------------------------

def db_path() -> Path:
    return Path(os.environ.get("NIRIKSHAK_DB", ROOT / "outputs" / "ledger.db"))


def outputs_dir() -> Path:
    return db_path().parent


def _conn() -> sqlite3.Connection:
    return connect(db_path())


def ensure_ledger() -> str | None:
    """Seed an empty ledger with a simulated shift; make sure the drift engine has run.

    Returns an error message if the drift engine refused to run (ledger fails
    verify_chain), else None.
    """
    conn = _conn()
    try:
        if conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 0:
            simulate_shift(conn)
        if conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0:
            try:
                engine.run(conn)
            except RuntimeError as e:
                return str(e)
        return None
    finally:
        conn.close()


# --- ledger reads -----------------------------------------------------------

_PARTS_SQL = """
SELECT p.seq, p.part_id, p.lot_id, p.recipe, p.ts, p.shift, p.image_sha256, p.score, p.verdict,
       p.heatmap_path, p.vib_rms, p.current_a, p.temp_c,
       (SELECT l.label FROM labels l WHERE l.part_id = p.part_id ORDER BY l.seq DESC LIMIT 1)
           AS operator_label,
       p.prev_hash, p.row_hash
FROM parts p ORDER BY p.seq
"""


def load_parts(limit: int | None = None) -> pd.DataFrame:
    """Ledger rows in insertion (chain) order. `limit` = first N rows (replays a shift)."""
    conn = _conn()
    try:
        sql = _PARTS_SQL + (" LIMIT ?" if limit is not None else "")
        return pd.read_sql_query(sql, conn, params=(limit,) if limit is not None else None)
    finally:
        conn.close()


def load_alerts() -> pd.DataFrame:
    """Rows of the `alerts` table, oldest first."""
    conn = _conn()
    try:
        return pd.read_sql_query("SELECT * FROM alerts ORDER BY ts, alert_id", conn)
    finally:
        conn.close()


def load_drift(parts: pd.DataFrame, window: int = 20) -> pd.DataFrame:
    """Per-part rolling mean of PASS scores and of vibration, for the live chart."""
    out = parts[["part_id", "ts", "score", "verdict", "vib_rms"]].copy()
    passes = out["verdict"] == "PASS"
    out["rolling_pass_score"] = (out["score"].where(passes)
                                 .rolling(window, min_periods=window // 2).mean())
    out["vib_roll"] = out["vib_rms"].rolling(window, min_periods=window // 2).mean()
    return out


def _engine_result() -> tuple[list[dict], engine.DriftResult | None]:
    conn = _conn()
    try:
        parts = engine.load_parts(conn)
    finally:
        conn.close()
    try:
        return parts, engine.detect_drift(parts)
    except ValueError:          # too few PASS parts for a baseline
        return parts, None


def drift_summary() -> dict:
    """Baseline and alert limit of the drift engine on the whole ledger."""
    _, res = _engine_result()
    if res is None:
        return {"baseline_mean": None, "baseline_sd": None, "limit": None}
    return {"baseline_mean": round(res.baseline_mean, 4), "baseline_sd": round(res.baseline_sd, 4),
            "limit": round(res.threshold, 4)}


@dataclass
class VerifyResult:
    ok: bool
    rows_checked: int
    first_bad_part: str | None
    head_hash: str | None
    table: str | None = None
    reason: str | None = None


def verify_ledger() -> VerifyResult:
    """verify_chain() over the `parts` and `labels` chains."""
    conn = _conn()
    try:
        r = verify_chain(conn)
        head = conn.execute("SELECT row_hash FROM parts ORDER BY seq DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    return VerifyResult(r.ok, r.rows_checked, r.bad_part_id, head[0] if head else None, r.table, r.reason)


# --- investigation ----------------------------------------------------------

@dataclass
class Investigation:
    lot_id: str | None
    report: dict | None
    pdf_path: Path | None
    note: str
    complaint_id: int | None = None
    report_id: int | None = None


def parse_lot(text: str) -> str | None:
    m = re.search(r"\blot\s*[-#:]?\s*L?(\d+)", text, re.IGNORECASE)
    return f"L{int(m.group(1))}" if m else None


def _hhmm(ts: str) -> str:
    return datetime.fromisoformat(ts).strftime("%H:%M")


def _min_between(a: str, b: str) -> float:
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60.0


def _part_at(parts: list[dict], ts: str) -> dict:
    """The ledger part captured at `ts` (or the last one before it)."""
    return max((p for p in parts if p["ts"] <= ts), key=lambda p: p["ts"], default=parts[0])


def _facts(conn: sqlite3.Connection, lot: str) -> dict | None:
    """All numbers the 8D needs for `lot`, computed from the ledger and its alert. None if no alert."""
    alert = conn.execute("SELECT * FROM alerts WHERE lot_id = ? ORDER BY ts LIMIT 1", (lot,)).fetchone()
    if alert is None:
        return None
    alert = dict(alert)
    parts = engine.load_parts(conn)
    res = engine.detect_drift(parts)
    eng_alert = next((a for a in res.alerts if a["window_start"] == alert["window_start"]), None)
    onset = next((o for o in res.sensor_onsets
                  if o["sensor"] == alert["leading_signal"] and eng_alert and o["alert_ts"] == eng_alert["ts"]),
                 None)
    ws, we = alert["window_start"], alert["window_end"]
    win = [p for p in parts if ws <= p["ts"] <= we]
    lot_rows = conn.execute("SELECT COUNT(*), MIN(recipe), GROUP_CONCAT(DISTINCT shift) FROM parts "
                            "WHERE lot_id = ?", (lot,)).fetchone()
    win_shifts = [r[0] for r in conn.execute(
        "SELECT DISTINCT shift FROM parts WHERE ts BETWEEN ? AND ? ORDER BY shift", (ws, we))]
    rejects = [p for p in win if p["verdict"] == "REJECT"]
    suspects = [p for p in win if p["verdict"] == "PASS"]
    # The station false-rejects some good parts all shift long, so "first reject" of the
    # drift means the first REJECT in the window that the operator confirmed as a real defect.
    confirmed_rej = [p for p in rejects if p["operator_label"] == "real_defect"]
    first_reject = min(confirmed_rej, key=lambda p: p["ts"]) if confirmed_rej else None
    heatmaps, image_paths = {}, {}
    for pid, hp, ip in conn.execute(
            "SELECT part_id, heatmap_path, image_path FROM parts WHERE ts BETWEEN ? AND ?", (ws, we)):
        heatmaps[pid], image_paths[pid] = hp, ip
    return {
        "lot": lot, "alert": alert, "eng_alert": eng_alert, "onset": onset, "res": res, "parts": parts,
        "window": win, "rejects": rejects, "suspects": suspects, "first_reject": first_reject,
        "heatmaps": heatmaps, "image_paths": image_paths,
        "lot_size": lot_rows[0], "recipe": lot_rows[1], "shifts": win_shifts,
        "start_part": win[0]["part_id"], "end_part": win[-1]["part_id"],
        "alert_part": _part_at(parts, alert["ts"])["part_id"],
        "onset_part": _part_at(parts, onset["onset_ts"])["part_id"] if onset and onset["onset_ts"] else None,
        "confirmed": sum(p["operator_label"] == "real_defect" for p in rejects),
        "false_alarms": sum(p["operator_label"] == "false_alarm" for p in rejects),
    }


TEMPLATE_HYPOTHESIS = "fixture clamp wear increased vibration and damaged the threads."


def _fill_report(template: dict, f: dict, complaint: dict, chart: Path, ledger: VerifyResult,
                 hypothesis: str = TEMPLATE_HYPOTHESIS) -> dict:
    """Sample 8D template with every fact replaced by ledger values.

    Kept from the template (stand-in for agent-written text, to be reviewed by the
    team): D1 team, the What row of Is/Is-not, 5-Why, D5-D7 actions, D8 text.
    `hypothesis` is the root-cause sentence appended to the D4 ledger evidence.
    """
    rep = copy.deepcopy(template)
    lot, a, o = f["lot"], f["alert"], f["onset"]
    ws, we = a["window_start"], a["window_end"]
    n_sus, n_rej = len(f["suspects"]), len(f["rejects"])
    date = datetime.fromisoformat(ws).strftime("%d %b %Y")
    shifts = "/".join(f["shifts"])
    sig = a["leading_signal"]
    lead_min = _min_between(o["onset_ts"], ws) if o and o["onset_ts"] else None

    rep["report_id"] = f"8D-{lot}-C{complaint['complaint_id']:04d}"
    rep["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rep["generated_by"] = "Nirikshak (facts from ledger; narrative from sample 8D template)"
    rep["complaint"].update({
        "complaint_id": f"CMP-{complaint['complaint_id']:04d}", "ts": complaint["ts"],
        "text": complaint["text"], "lot_id": lot, "recipe": f["recipe"], "lot_size": f["lot_size"],
    })

    labels = f"{f['confirmed']} confirmed real_defect, {f['false_alarms']} false_alarm by operator"
    d2 = rep["D2_problem"]
    d2["summary"] = (
        f"Customer complaint: \"{complaint['text']}\". The ledger holds a drift alert for lot {lot} at "
        f"{_hhmm(a['ts'])} ({f['alert_part']}). The drift window {_hhmm(ws)}-{_hhmm(we)} on {date} "
        f"({f['start_part']} to {f['end_part']}) contains {len(f['window'])} parts: {n_rej} rejected at the "
        f"station ({labels}) and {n_sus} that passed and may have shipped. The complaint does not name "
        f"part IDs, so every PASS part in the window is treated as suspect.")
    d2["is_is_not"] = [
        d2["is_is_not"][0],
        {"q": "Where", "is": f"Lot {lot}, recipe {f['recipe']}", "is_not": "Parts outside the drift window"},
        {"q": "When", "is": f"{date}, shift {shifts}, {_hhmm(ws)}-{_hhmm(we)}",
         "is_not": f"Before {_hhmm(ws)} or after {_hhmm(we)}"},
        {"q": "How many", "is": f"{n_rej} station rejects; {n_sus} PASS parts at risk",
         "is_not": "Parts outside the drift window"},
    ]
    d2["evidence"] = [p["part_id"] for p in f["rejects"]] + [ws, we]

    d3 = rep["D3_containment"]
    d3["summary"] = (
        f"All {n_sus} PASS parts inspected inside the drift window ({_hhmm(ws)}-{_hhmm(we)}) are listed for "
        f"quarantine and 100% re-inspection. The {n_rej} parts rejected at the station are held in the red "
        f"bin. Parts outside the window are not suspect on the ledger evidence.")
    d3["actions"][0]["action"] = f"Quarantine {n_sus} suspect parts (Annex A)"
    d3["actions"][1]["action"] = f"Customer stock sort: lot {lot}, part IDs in Annex A"
    d3["evidence"] = ["Annex A containment list", f["start_part"], f["end_part"]]

    d4 = rep["D4_root_cause"]
    if lead_min is not None:
        sensor_txt = (f"{sig} left its baseline ({o['baseline_mean']:.2f}) at {_hhmm(o['onset_ts'])} "
                      f"({f['onset_part']}), {lead_min:.1f} min before the anomaly-score drift began at "
                      f"{_hhmm(ws)}; correlation with score inside the window r={o['corr']:.2f}.")
    else:
        sensor_txt = "No sensor changed before the score drift."
    quiet = [s for s in engine.SENSORS if s != sig]
    fr = f["first_reject"]
    reject_txt = (f" The first confirmed real-defect reject came at {_hhmm(fr['ts'])} ({fr['part_id']})."
                  if fr else "")
    d4["statement"] = (
        f"Ledger evidence: {sensor_txt} {', '.join(quiet)} showed no related change. The PASS-score rolling "
        f"mean crossed the drift limit {f['res'].threshold:.3f} at {_hhmm(a['ts'])} ({f['alert_part']})."
        f"{reject_txt} Hypothesis to be confirmed by the team: {hypothesis}")
    d4["leading_signal"] = sig
    if fr:
        gap = _min_between(a["ts"], fr["ts"])
        when = f"{gap:.1f} min before" if gap >= 0 else f"{-gap:.1f} min after"
        d4["escape_point"] = (f"The drift alert at {_hhmm(a['ts'])} came {when} the first confirmed reject "
                              f"({_hhmm(fr['ts'])}), but no hold rule tied alerts to dispatch.")
    d4["evidence"] = ["drift_chart", *([f["onset_part"]] if f["onset_part"] else []), f["alert_part"],
                      *([fr["part_id"]] if fr else [])]

    d6 = rep["D6_implementation_validation"]
    d6["validation"][0]["target"] = f"< {f['res'].threshold:.3f}"
    if o:
        d6["validation"][1].update(check=f"{sig} rolling mean", target=f"~{o['baseline_mean']:.2f}")

    def _row(p):
        return {"part_id": p["part_id"], "lot_id": p["lot_id"], "ts": p["ts"], "score": float(p["score"]),
                "verdict": p["verdict"], "operator_label": p["operator_label"]}

    containment = [{**_row(p), "reason": "PASS inside drift window",
                    "action": "Quarantine + 100% re-inspect"} for p in f["suspects"]]
    containment += [{**_row(p), "reason": "Rejected at station", "action": "Red bin, scrap after analysis"}
                    for p in f["rejects"]]
    def _heatmap(p):
        h = f["heatmaps"].get(p["part_id"])
        return str(ROOT / h) if h else None

    # Distinct heatmaps, confirmed real defects first. (Simulated parts replay test images with
    # replacement, so two parts can share one image and heatmap.)
    shown = list(dict.fromkeys(h for h in map(_heatmap, sorted(
        f["rejects"], key=lambda p: (p["operator_label"] != "real_defect", p["ts"]))) if h))[:MAX_HEATMAPS]
    rep["evidence"] = {
        "lot_id": lot,
        "parts": [{**_row(p), "vib_rms": p["vib_rms"], "heatmap_path": _heatmap(p)} for p in f["rejects"]],
        "drift_window": {"start": ws, "end": we, "start_part": f["start_part"], "end_part": f["end_part"],
                         "alert_id": a["alert_id"], "alert_ts": a["ts"], "alert_part": f["alert_part"],
                         "leading_signal": sig,
                         "leading_signal_ts": o["onset_ts"] if o else None,
                         "lead_min": round(lead_min, 1) if lead_min is not None else None,
                         "corr": round(o["corr"], 3) if o else None,
                         "description": a["description"]},
        "drift_chart_path": str(chart),
        "heatmap_paths": shown,
        "containment_list": containment,
        "ledger": {"rows_checked": ledger.rows_checked, "chain_ok": ledger.ok, "head_hash": ledger.head_hash},
    }
    return rep


def lot_facts(conn: sqlite3.Connection, complaint_text: str) -> tuple[str | None, dict | None, str | None]:
    """(lot, facts, None) or (lot, None, message) when there is nothing to build an 8D on."""
    lot = parse_lot(complaint_text)
    if lot is None:
        return None, None, "Could not find a lot number in the complaint (e.g. 'Lot 47')."
    if conn.execute("SELECT 1 FROM parts WHERE lot_id = ? LIMIT 1", (lot,)).fetchone() is None:
        return lot, None, f"Lot {lot} is not in the ledger."
    f = _facts(conn, lot)
    if f is None:
        return lot, None, f"No drift alert for lot {lot} in the ledger; no drift window to build an 8D on."
    return lot, f, None


def record_complaint(conn: sqlite3.Connection, complaint_text: str, lot: str) -> dict:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cur = conn.execute("INSERT INTO complaints (ts, text, lot_id, status) VALUES (?, ?, ?, 'investigating')",
                       (now, complaint_text, lot))
    return {"complaint_id": int(cur.lastrowid), "ts": now, "text": complaint_text}


def template_report(f: dict, complaint: dict, hypothesis: str = TEMPLATE_HYPOTHESIS) -> dict:
    """Drift chart + sample template filled with ledger facts (no agent text yet)."""
    chart = engine_plot(f, outputs_dir() / f"8D_{f['lot']}_drift.png")
    return _fill_report(json.loads(SAMPLE_8D.read_text()), f, complaint, chart, verify_ledger(), hypothesis)


def render_and_store(conn: sqlite3.Connection, rep: dict, complaint: dict) -> tuple[Path, int]:
    """Render the PDF and keep the unsigned draft in `reports_8d`."""
    pdf = render_8d_pdf(rep, outputs_dir() / f"8D_{rep['evidence']['lot_id']}.pdf", base_dir=SAMPLE_8D.parent)
    cur = conn.execute("INSERT INTO reports_8d (complaint_id, json, pdf_path) VALUES (?, ?, ?)",
                       (complaint["complaint_id"], json.dumps(rep), str(pdf)))
    return pdf, int(cur.lastrowid)


def investigate(complaint_text: str, use_agents: bool = False, llm=None) -> Investigation:
    """Complaint text -> 8D report dict + rendered PDF, with evidence from the ledger.

    Records the complaint in `complaints` and the draft in `reports_8d` (unsigned).
    use_agents=True: the agents write the narrative (nirikshak/agents/graph.py). That path
    falls back by itself (recorded Gemma run, then template); if it raises, the template
    path below runs and the note says why. `llm` overrides the Ollama client (tests).
    """
    prefix = ""
    if use_agents:
        from nirikshak.agents.graph import run_investigation
        try:
            return run_investigation(complaint_text, llm=llm).investigation
        except Exception as e:                                  # noqa: BLE001 - always produce a draft
            prefix = f"Agents failed ({type(e).__name__}: {e}); template narrative used. "
    conn = _conn()
    try:
        lot, f, msg = lot_facts(conn, complaint_text)
        if f is None:
            return Investigation(lot, None, None, msg)
        complaint = record_complaint(conn, complaint_text, lot)
        rep = template_report(f, complaint)
        pdf, report_id = render_and_store(conn, rep, complaint)
    finally:
        conn.close()
    note = (f"{prefix}Evidence from the ledger and alert #{f['alert']['alert_id']} for {lot}. D-section "
            f"narrative is the sample 8D template.")
    return Investigation(lot, rep, pdf, note, complaint["complaint_id"], report_id)


def engine_plot(f: dict, path: Path) -> Path:
    from nirikshak.drift.plot import plot_drift
    return plot_drift(f["parts"], f["res"], path, reject_threshold=THRESHOLD)
