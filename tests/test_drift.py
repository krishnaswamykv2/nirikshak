from datetime import datetime

import pytest

from nirikshak.drift.engine import detect_drift, load_parts, run
from nirikshak.ledger import connect
from nirikshak.simulate.shift import SimConfig, generate_parts, simulate_shift


def _min(a, b):
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60


@pytest.fixture
def ledger():
    conn = connect(":memory:")
    truth = simulate_shift(conn).truth
    return conn, truth


def test_alert_written_to_table(ledger):
    conn, truth = ledger
    res = run(conn)
    assert len(res.alerts) == 1
    rows = conn.execute("SELECT * FROM alerts").fetchall()
    assert len(rows) == 1
    row = dict(rows[0])
    assert row["alert_id"] == "ALR-0001"
    assert row["lot_id"] == "L47"
    assert row["leading_signal"] == "vib_rms"
    assert row["window_start"] < row["ts"] <= row["window_end"]
    assert "vib_rms" in row["description"]


def test_run_is_idempotent(ledger):
    conn, _ = ledger
    run(conn)
    run(conn)
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1


def test_window_matches_truth_and_contains_all_rejects(ledger):
    conn, truth = ledger
    parts = load_parts(conn)
    a = detect_drift(parts).alerts[0]
    assert abs(_min(truth["score_onset_ts"], a["window_start"])) <= 5
    assert 0 <= _min(truth["drift_end_ts"], a["window_end"]) <= 10
    rejects = [p["ts"] for p in parts if p["verdict"] == "REJECT"]
    assert rejects and all(a["window_start"] <= t <= a["window_end"] for t in rejects)
    # warns before rejects start
    assert a["ts"] < min(rejects)


def test_leading_signal_lead_time(ledger):
    conn, _ = ledger
    a = detect_drift(load_parts(conn)).alerts[0]
    assert a["leading_signal"] == "vib_rms"
    assert 5 <= a["lead_min"] <= 15
    assert a["corr"] > 0.5


def test_clean_shift_has_no_alert():
    for seed in range(40, 50):
        assert detect_drift(generate_parts(SimConfig(seed=seed, drift_lot=None)).parts).alerts == []


@pytest.mark.parametrize("seed", range(40, 60))
def test_robust_across_seeds(seed):
    res = generate_parts(SimConfig(seed=seed))
    alerts = detect_drift(res.parts).alerts
    assert len(alerts) == 1
    a = alerts[0]
    assert a["lot_id"] == "L47" and a["leading_signal"] == "vib_rms"
    assert 3 <= a["lead_min"] <= 20
    first_reject = min(p["ts"] for p in res.parts if p["verdict"] == "REJECT")
    assert a["ts"] < first_reject


def test_plot_writes_png(ledger, tmp_path):
    from nirikshak.drift.plot import plot_drift
    conn, _ = ledger
    parts = load_parts(conn)
    out = plot_drift(parts, detect_drift(parts), tmp_path / "drift.png")
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
