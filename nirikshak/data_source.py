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
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from nirikshak.drift import engine
from nirikshak.ledger import connect, verify_chain
from nirikshak.report.render import render_8d_pdf
from nirikshak.report.signal_templates import hypothesis_for, template_for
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

DEFAULT_SUPPLIER = "Demo supplier A (simulated)"   # whose station the Supplier pages show
_local = threading.local()     # per-thread ledger override (Streamlit runs each session in its own thread)


def main_db_path() -> Path:
    """The dashboard's own ledger: NIRIKSHAK_DB, else outputs/ledger.db (ignores using_db)."""
    return Path(os.environ.get("NIRIKSHAK_DB", ROOT / "outputs" / "ledger.db"))


def db_path() -> Path:
    return Path(getattr(_local, "db", None) or main_db_path())


def supplier_name() -> str:
    """Supplier that owns the current ledger (NIRIKSHAK_SUPPLIER for the main one)."""
    return getattr(_local, "supplier", None) or os.environ.get("NIRIKSHAK_SUPPLIER", DEFAULT_SUPPLIER)


@contextmanager
def using_db(path: str | Path, supplier: str | None = None):
    """Run data_source functions on another ledger file (e.g. a simulated supplier's), in this thread only."""
    old = getattr(_local, "db", None), getattr(_local, "supplier", None)
    _local.db, _local.supplier = str(path), supplier
    try:
        yield
    finally:
        _local.db, _local.supplier = old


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
    _apply_signal_template(rep, f, a["leading_signal"], complaint["ts"])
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
    d4["root_cause_category"] = template_for(sig)["root_cause_category"]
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


def _apply_signal_template(rep: dict, f: dict, sig: str, complaint_ts: str) -> None:
    """Swap the sample's vibration story for the leading signal's template text (signal_templates.py).

    No-op for vib_rms (the sample is written for it). The What row then names the defect types of the
    confirmed rejects in the drift window (from the ledger) instead of the sample's thread damage.
    """
    t = template_for(sig)
    if "five_why" not in t:
        return
    from nirikshak.agents.tools import defect_types      # lazy: agents.tools imports this module
    start = datetime.fromisoformat(complaint_ts).date()
    acts = lambda xs: [{"action": a, "owner": o, "due": (start + timedelta(days=d)).isoformat()} for a, o, d in xs]
    seen, not_seen = defect_types(f)
    rep["D2_problem"]["is_is_not"][0] = {
        "q": "What", "is": ", ".join(f"{k.replace('_', ' ')} x{v}" for k, v in seen.items()) or "Defect as reported",
        "is_not": ", ".join(k.replace("_", " ") for k in not_seen) or "-"}
    rep["D4_root_cause"]["five_why"] = list(t["five_why"])
    rep["D5_corrective_action"]["actions"] = acts(t["d5"])
    rep["D6_implementation_validation"]["summary"] = t["d6_summary"]
    rep["D7_prevent_recurrence"]["actions"] = acts(t["d7"])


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


def template_report(f: dict, complaint: dict, hypothesis: str | None = None) -> dict:
    """Drift chart + sample template filled with ledger facts (no agent text yet).

    hypothesis None = the template hypothesis for the alert's leading signal."""
    hypothesis = hypothesis or hypothesis_for(f["alert"]["leading_signal"], TEMPLATE_HYPOTHESIS)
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


# --- dashboard helpers (read-only except sign_report) -----------------------------

RECIPE_JSON = Path(__file__).parent / "inspect" / "recipes" / "screw.json"
BENCH_SEEDS = ROOT / "bench" / "drift_seeds.csv"


def recipe_info() -> dict:
    """The station recipe as trained and measured (nirikshak/inspect/recipes/screw.json)."""
    r = json.loads(RECIPE_JSON.read_text(encoding="utf-8"))
    m = r.get("metrics", {})
    parts = Path(r.get("checkpoint", "")).parts         # models/<Model>/MVTecAD/<recipe>/<version>/...
    version = parts[parts.index(r["recipe"]) + 1] if r["recipe"] in parts[:-1] else None
    return {"recipe": r["recipe"], "model": r["model"], "threshold": r["threshold"], "version": version,
            "station_recipe": f"{r['recipe']}_{version}" if version else r["recipe"],
            "image_auroc": m.get("image_auroc"), "pixel_auroc": m.get("pixel_auroc"),
            "f1": m.get("f1"), "n_test": (m.get("n_good") or 0) + (m.get("n_defective") or 0)}


def early_warning() -> dict | None:
    """Drift-engine seed benchmark (bench/drift_seeds.csv): runs that alerted before the first real defect."""
    if not BENCH_SEEDS.exists():
        return None
    b = pd.read_csv(BENCH_SEEDS)
    return {"runs": len(b), "alerted_first": int(b["alert_before_first_defect"].sum()),
            "median_warning_min": float(b["warning_min"].median()),
            "false_alerts": int(b["false_alerts"].sum())}


def defect_type(image_path: str | None) -> str | None:
    """MVTec class of the replayed source image (its folder name), e.g. 'thread_side'."""
    if not image_path:
        return None
    return Path(image_path).parent.name


def load_image_paths() -> dict[str, str | None]:
    """part_id -> image_path (the captured / replayed source image)."""
    conn = _conn()
    try:
        return dict(conn.execute("SELECT part_id, image_path FROM parts"))
    finally:
        conn.close()


def load_reports() -> pd.DataFrame:
    """8D drafts with their complaint (newest first); json left out."""
    conn = _conn()
    try:
        return pd.read_sql_query(
            "SELECT r.report_id, r.complaint_id, r.pdf_path, r.signed_by, r.signed_at, c.lot_id, c.text, "
            "c.ts AS complaint_ts, c.status FROM reports_8d r LEFT JOIN complaints c USING (complaint_id) "
            "ORDER BY r.report_id DESC", conn)
    finally:
        conn.close()


def sign_report(report_id: int, signed_by: str, synthetic: bool = False,
                source: str = "signed in the dashboard") -> VerifyResult:
    """Human sign-off: verify the ledger, then write signed_by/signed_at on the 8D draft.

    Refuses (ValueError) on an empty name, an unknown or already-signed report, or a broken chain.
    The signed 8D then adds one entry to the failure-pattern knowledge base (nirikshak/oem/kb.py),
    tagged with supplier_name(); `synthetic` / `source` mark seeded entries.
    """
    name = (signed_by or "").strip()
    if not name:
        raise ValueError("A name is required to sign the 8D.")
    v = verify_ledger()
    if not v.ok:
        raise ValueError(f"Ledger chain broken in {v.table} at {v.first_bad_part}; not signing.")
    conn = _conn()
    try:
        row = conn.execute("SELECT signed_by FROM reports_8d WHERE report_id = ?", (report_id,)).fetchone()
        if row is None:
            raise ValueError(f"No 8D report {report_id}.")
        if row[0]:
            raise ValueError(f"8D report {report_id} is already signed by {row[0]}.")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn.execute("UPDATE reports_8d SET signed_by = ?, signed_at = ? WHERE report_id = ?",
                     (name, now, report_id))
        conn.execute("UPDATE complaints SET status = 'signed' WHERE complaint_id = "
                     "(SELECT complaint_id FROM reports_8d WHERE report_id = ?)", (report_id,))
    finally:
        conn.close()
    from nirikshak.oem import kb
    kb.add_signed_report(get_report(report_id), supplier_name(), synthetic=synthetic, source=source)
    return v


@dataclass
class TamperResult:
    part_id: str
    old_score: float
    new_score: float
    result: VerifyResult


def tamper_demo(part_id: str, delta: float = -0.2) -> TamperResult:
    """Copy the ledger to a temp file, change one part's score there, run verify_chain on the copy.

    The real ledger is only read (sqlite backup API), never written.
    """
    import tempfile
    src = sqlite3.connect(f"file:{db_path()}?mode=ro", uri=True)
    with tempfile.TemporaryDirectory() as tmp:
        copy_path = Path(tmp) / "ledger_copy.db"
        dst = sqlite3.connect(copy_path)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
        conn = connect(copy_path)
        try:
            row = conn.execute("SELECT score FROM parts WHERE part_id = ?", (part_id,)).fetchone()
            if row is None:
                raise ValueError(f"Part {part_id} is not in the ledger.")
            old = float(row[0])
            new = round(max(0.0, old + delta), 4)
            conn.execute("UPDATE parts SET score = ? WHERE part_id = ?", (new, part_id))
            r = verify_chain(conn)
        finally:
            conn.close()
    return TamperResult(part_id, old, new,
                        VerifyResult(r.ok, r.rows_checked, r.bad_part_id, None, r.table, r.reason))


def alert_summary(lot: str | None = None) -> dict | None:
    """Ledger facts behind the first drift alert (of `lot`, or of any lot): timings, counts, defect types.

    None if there is no alert. Every value is computed from the ledger and the alerts table.
    """
    conn = _conn()
    try:
        if lot is None:
            row = conn.execute("SELECT lot_id FROM alerts ORDER BY ts LIMIT 1").fetchone()
            if row is None:
                return None
            lot = row[0]
        f = _facts(conn, lot)
        if f is None:
            return None
        img = dict(conn.execute("SELECT part_id, image_path FROM parts WHERE lot_id = ?", (lot,)))
    finally:
        conn.close()
    a, o, fr = f["alert"], f["onset"], f["first_reject"]
    confirmed = [p for p in f["rejects"] if p["operator_label"] == "real_defect"]
    types: dict[str, int] = {}
    for p in confirmed:
        t = defect_type(img.get(p["part_id"]) or f["image_paths"].get(p["part_id"]))
        types[t] = types.get(t, 0) + 1
    return {
        "lot": lot, "alert_id": a["alert_id"], "alert_ts": a["ts"], "alert_part": f["alert_part"],
        "window_start": a["window_start"], "window_end": a["window_end"],
        "start_part": f["start_part"], "end_part": f["end_part"],
        "leading_signal": a["leading_signal"],
        "onset_ts": o["onset_ts"] if o else None, "onset_part": f["onset_part"],
        "onset_baseline": o["baseline_mean"] if o else None, "corr": o["corr"] if o else None,
        "onset_to_alert_min": _min_between(o["onset_ts"], a["ts"]) if o and o["onset_ts"] else None,
        "first_reject_ts": fr["ts"] if fr else None, "first_reject_part": fr["part_id"] if fr else None,
        "alert_to_reject_min": _min_between(a["ts"], fr["ts"]) if fr else None,
        "n_window": len(f["window"]), "n_rejects": len(f["rejects"]), "n_suspects": len(f["suspects"]),
        "n_confirmed": f["confirmed"], "n_false_alarms": f["false_alarms"],
        "quiet_sensors": [s for s in engine.SENSORS if s != a["leading_signal"]],
        "defect_types": dict(sorted(types.items(), key=lambda kv: -kv[1])),
        "drift_limit": f["res"].threshold, "baseline_mean": f["res"].baseline_mean,
    }


def defect_classes() -> list[str]:
    """Defect classes of the recipe's test set (screw_scores.csv), 'good' excluded."""
    path = ROOT / json.loads(RECIPE_JSON.read_text(encoding="utf-8"))["scores_csv"]
    if not path.exists():
        return []
    return sorted(set(pd.read_csv(path)["defect_type"]) - {"good"})


_REPORT_SQL = ("SELECT r.*, c.text, c.lot_id, c.status FROM reports_8d r LEFT JOIN complaints c "
               "USING (complaint_id)")


def _report_row(sql: str, params: tuple) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute(_REPORT_SQL + sql, params).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    d = dict(row)
    d["report"] = json.loads(d.pop("json"))
    return d


def get_report(report_id: int) -> dict | None:
    """One 8D draft by report_id, with its parsed JSON and sign-off fields."""
    return _report_row(" WHERE r.report_id = ?", (report_id,))


def latest_report(lot: str | None = None) -> dict | None:
    """Newest 8D draft (of `lot`), with its parsed JSON, or None."""
    return _report_row((" WHERE c.lot_id = ?" if lot else "") + " ORDER BY r.report_id DESC LIMIT 1",
                       (lot,) if lot else ())



def sensor_baselines() -> dict[str, tuple[float, float]]:
    """sensor -> (mean, sd) over the drift engine's baseline period (first `baseline_n` parts)."""
    n = engine.DriftConfig().baseline_n
    p = load_parts(n)
    return {s: (float(p[s].mean()), float(p[s].std(ddof=1))) for s in engine.SENSORS}


def score_baseline() -> tuple[float, float] | None:
    """(mean, sd) of the drift engine's PASS-score baseline, or None if it cannot run."""
    s = drift_summary()
    return (s["baseline_mean"], s["baseline_sd"]) if s["baseline_mean"] is not None else None


def load_labels() -> pd.DataFrame:
    """All `labels` rows in chain order (part_id, ts, label, labelled_by)."""
    conn = _conn()
    try:
        return pd.read_sql_query("SELECT part_id, ts, label, labelled_by FROM labels ORDER BY seq", conn)
    finally:
        conn.close()
