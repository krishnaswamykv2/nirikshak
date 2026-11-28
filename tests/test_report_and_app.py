"""8D renderer, data_source on the real ledger, and the Streamlit app."""
import copy
import json
from pathlib import Path

import pytest

from nirikshak import data_source as ds
from nirikshak.ledger import connect
from nirikshak.report.render import SECTIONS, check_pdf, render_8d_pdf, validate

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "nirikshak" / "report" / "samples" / "lot47_8d.json"
COMPLAINT = "Lot 47: 3 screws with damaged threads"


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    """A fresh ledger file with one simulated shift and its drift alert."""
    db = tmp_path / "ledger.db"
    monkeypatch.setenv("NIRIKSHAK_DB", str(db))
    assert ds.ensure_ledger() is None
    return db


# --- renderer on the static sample template ---------------------------------

def test_sample_pdf_renders_every_section(tmp_path):
    pdf = render_8d_pdf(SAMPLE, tmp_path / "8d.pdf")
    res = check_pdf(pdf)
    assert all(res["sections"].values()), res["sections"]
    assert res["annex"]
    assert res["images"] == 4          # drift chart + 3 heatmaps


def test_validate_rejects_missing_section():
    bad = copy.deepcopy(json.loads(SAMPLE.read_text()))
    del bad["D4_root_cause"]
    with pytest.raises(ValueError, match="D4_root_cause"):
        validate(bad)
    assert len(SECTIONS) == 8


# --- data_source reads the real ledger --------------------------------------

def test_ensure_ledger_seeds_once(ledger):
    assert len(ds.load_parts()) == 500
    assert len(ds.load_alerts()) == 1
    ds.ensure_ledger()
    assert len(ds.load_parts()) == 500 and len(ds.load_alerts()) == 1


def test_load_parts_is_ledger_in_chain_order(ledger):
    df = ds.load_parts()
    conn = connect(ledger)
    rows = conn.execute("SELECT part_id, row_hash FROM parts ORDER BY seq").fetchall()
    assert list(df["part_id"]) == [r[0] for r in rows]
    assert list(df["row_hash"]) == [r[1] for r in rows]
    assert set(df.loc[df["verdict"] == "REJECT", "operator_label"]) == {"real_defect", "false_alarm"}
    assert df.loc[df["verdict"] == "PASS", "operator_label"].isna().all()
    assert list(ds.load_parts(10)["part_id"]) == [r[0] for r in rows[:10]]


def test_alerts_come_from_alerts_table(ledger):
    a = ds.load_alerts().iloc[0]
    row = dict(connect(ledger).execute("SELECT * FROM alerts").fetchone())
    assert a.to_dict() == row
    assert row["lot_id"] == "L47" and row["leading_signal"] == "vib_rms"
    assert ds.drift_summary()["limit"] > ds.drift_summary()["baseline_mean"]


def test_verify_ledger_calls_verify_chain(ledger):
    r = ds.verify_ledger()
    n_labels = connect(ledger).execute("SELECT COUNT(*) FROM labels").fetchone()[0]
    assert r.ok and r.rows_checked == 500 + n_labels
    connect(ledger).execute("UPDATE parts SET score = 0.1 WHERE part_id = 'L46-0050'")
    r = ds.verify_ledger()
    assert not r.ok and r.table == "parts" and r.first_bad_part == "L46-0050"


# --- investigate: sample narrative, ledger facts ----------------------------

def test_investigate_evidence_is_from_ledger(ledger):
    inv = ds.investigate(COMPLAINT)
    assert inv.lot_id == "L47" and inv.report is not None
    rep, ev = inv.report, inv.report["evidence"]
    validate(rep)
    conn = connect(ledger)
    alert = dict(conn.execute("SELECT * FROM alerts WHERE lot_id = 'L47'").fetchone())
    w = ev["drift_window"]
    assert (w["start"], w["end"], w["alert_ts"], w["leading_signal"]) == (
        alert["window_start"], alert["window_end"], alert["ts"], alert["leading_signal"])
    assert w["leading_signal_ts"] < w["start"] and w["lead_min"] > 0

    by_id = {r["part_id"]: dict(r) for r in conn.execute("SELECT * FROM parts")}
    in_window = {pid for pid, r in by_id.items() if w["start"] <= r["ts"] <= w["end"]}
    assert {c["part_id"] for c in ev["containment_list"]} == in_window
    for c in ev["containment_list"] + ev["parts"]:
        assert (c["ts"], c["score"], c["verdict"]) == tuple(by_id[c["part_id"]][k] for k in ("ts", "score", "verdict"))
    assert {p["part_id"] for p in ev["parts"]} == {p for p in in_window if by_id[p]["verdict"] == "REJECT"}
    for p in ev["parts"]:       # heatmap evidence is the ledger's heatmap_path for that part
        assert Path(p["heatmap_path"]) == ROOT / by_id[p["part_id"]]["heatmap_path"]
    assert ev["ledger"]["chain_ok"]
    assert Path(ev["drift_chart_path"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # No sample-only facts left in the text (sample IDs/times are from a different, 320-part lot)
    text = json.dumps({k: rep[k] for k in rep if k != "evidence"})
    for stale in ("L47-0213", "L47-0160", "16:33", "18:48", "132 PASS"):
        assert stale not in text, stale
    n_sus = sum(c["verdict"] == "PASS" for c in ev["containment_list"])
    assert f"Quarantine {n_sus} suspect parts" in rep["D3_containment"]["actions"][0]["action"]
    assert w["start"][11:16] in rep["D2_problem"]["summary"]


def test_investigate_renders_pdf_and_records_draft(ledger):
    inv = ds.investigate(COMPLAINT)
    res = check_pdf(inv.pdf_path)
    assert all(res["sections"].values()) and res["annex"]
    heatmaps = inv.report["evidence"]["heatmap_paths"]
    assert 0 < len(heatmaps) <= ds.MAX_HEATMAPS and len(set(heatmaps)) == len(heatmaps)
    # drift chart + every heatmap present on disk (outputs/ is git-ignored, so may be absent)
    assert res["images"] == 1 + sum(Path(h).exists() for h in heatmaps)
    conn = connect(ledger)
    c = dict(conn.execute("SELECT * FROM complaints").fetchone())
    r = dict(conn.execute("SELECT * FROM reports_8d").fetchone())
    assert c["lot_id"] == "L47" and c["text"] == COMPLAINT
    assert r["complaint_id"] == c["complaint_id"] and r["signed_by"] is None
    assert json.loads(r["json"])["evidence"]["drift_window"] == inv.report["evidence"]["drift_window"]


@pytest.mark.parametrize("text, note", [
    ("Lot 45: 2 screws with damaged threads", "No drift alert for lot L45"),
    ("Lot 99: dents", "not in the ledger"),
    ("damaged threads, no lot given", "Could not find a lot"),
])
def test_investigate_without_evidence(ledger, text, note):
    inv = ds.investigate(text)
    assert inv.report is None and inv.pdf_path is None and note in inv.note
    assert connect(ledger).execute("SELECT COUNT(*) FROM reports_8d").fetchone()[0] == 0


# --- app --------------------------------------------------------------------

def _app():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()


def test_app_flow(ledger):
    at = _app()
    assert not at.exception
    {b.label: b for b in at.button}["Skip to end"].click().run()
    assert any("Drift alert #1" in w.value for w in at.warning)
    {b.label: b for b in at.button}["Verify ledger"].click().run()
    assert "Chain intact" in at.success[0].value
    {b.label: b for b in at.button}["Investigate"].click().run()
    assert not at.exception
    assert len(at.get("download_button")) == 1


def test_app_shows_broken_chain(ledger):
    connect(ledger).execute("UPDATE parts SET verdict = 'PASS' WHERE part_id = "
                            "(SELECT part_id FROM parts WHERE verdict = 'REJECT' LIMIT 1)")
    at = _app()
    {b.label: b for b in at.button}["Verify ledger"].click().run()
    assert not at.exception
    assert "Chain broken in `parts`" in at.error[0].value
