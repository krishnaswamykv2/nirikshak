from datetime import datetime

import pytest

from nirikshak.drift.engine import detect_drift, load_parts, run
from nirikshak.ledger import connect
from nirikshak.simulate.shift import SimConfig, generate_parts, simulate_shift


def _min(a, b):
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60


def _first_real_defect(res):
    """Earliest REJECT the operator confirmed as real_defect (good parts are false-rejected all shift)."""
    ids = {lab["part_id"] for lab in res.labels if lab["label"] == "real_defect"}
    return min(p["ts"] for p in res.parts if p["part_id"] in ids)


@pytest.fixture
def ledger():
    conn = connect(":memory:")
    res = simulate_shift(conn)
    return conn, res


def test_alert_written_to_table(ledger):
    conn, _ = ledger
    res = run(conn)
    assert len(res.alerts) == 1
    rows = conn.execute("SELECT * FROM alerts").fetchall()
    assert len(rows) == 1
    row = dict(rows[0])
    assert row["alert_id"] == 1
    assert row["lot_id"] == "L47"
    assert row["leading_signal"] == "vib_rms"
    assert row["window_start"] < row["ts"] <= row["window_end"]
    assert "vib_rms" in row["description"]
    win = load_parts(conn)
    win_rej = [p for p in win if p["verdict"] == "REJECT" and row["window_start"] <= p["ts"] <= row["window_end"]]
    n_rd = sum(p["operator_label"] == "real_defect" for p in win_rej)
    n_fa = sum(p["operator_label"] == "false_alarm" for p in win_rej)
    assert f"{len(win_rej)} REJECT ({n_rd} confirmed real_defect, {n_fa} false_alarm" in row["description"]


def test_load_parts_carries_current_label(ledger):
    conn, _ = ledger
    from nirikshak.ledger import append_label
    parts = load_parts(conn)
    assert all(p["operator_label"] in ("real_defect", "false_alarm") for p in parts if p["verdict"] == "REJECT")
    assert all(p["operator_label"] is None for p in parts if p["verdict"] == "PASS")
    before = detect_drift(parts).alerts[0]
    rej = next(p for p in parts if p["operator_label"] == "real_defect")
    # a correction is a new label row; the latest one wins
    append_label(conn, rej["part_id"], "false_alarm", "QE-1", ts="2026-12-01T09:00:00")
    again = {p["part_id"]: p for p in load_parts(conn)}
    assert again[rej["part_id"]]["operator_label"] == "false_alarm"
    after = detect_drift(list(again.values())).alerts[0]
    assert after["n_false_alarm"] == before["n_false_alarm"] + 1
    assert f"{after['n_false_alarm']} false_alarm" in after["description"]


def test_run_refuses_tampered_ledger(ledger):
    conn, _ = ledger
    conn.execute("UPDATE parts SET score = 0.2 WHERE part_id = 'L47-0100'")
    with pytest.raises(RuntimeError, match="verify_chain"):
        run(conn)
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_run_is_idempotent(ledger):
    conn, _ = ledger
    run(conn)
    run(conn)
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1


def test_window_matches_truth_and_contains_all_real_defects(ledger):
    conn, res = ledger
    truth = res.truth
    parts = load_parts(conn)
    a = detect_drift(parts).alerts[0]
    assert abs(_min(truth["score_onset_ts"], a["window_start"])) <= 5
    assert 0 <= _min(truth["drift_end_ts"], a["window_end"]) <= 10
    real = [p["ts"] for p in parts if p["operator_label"] == "real_defect"]
    assert real and all(a["window_start"] <= t <= a["window_end"] for t in real)
    # warns before the first confirmed real-defect reject
    assert a["ts"] < _first_real_defect(res)


def test_leading_signal_lead_time(ledger):
    conn, _ = ledger
    a = detect_drift(load_parts(conn)).alerts[0]
    assert a["leading_signal"] == "vib_rms"
    assert 5 <= a["lead_min"] <= 15
    assert a["corr"] > 0.5


def test_clean_shift_has_no_alert():
    for seed in range(40, 50):
        assert detect_drift(generate_parts(SimConfig(seed=seed, drift_lot=None)).parts).alerts == []


@pytest.mark.parametrize("seed", range(40, 61))
def test_alert_robust_across_seeds(seed):
    res = generate_parts(SimConfig(seed=seed))
    alerts = detect_drift(res.parts).alerts
    assert len(alerts) == 1
    a = alerts[0]
    assert a["lot_id"] == "L47"
    assert a["ts"] < _first_real_defect(res)


def test_leading_signal_across_seeds():
    """Per-part scores are real image scores, so the vib-score correlation is noisy: measured
    20 of 21 seeds (40-60) find vib_rms leading, lead 9-17 min (true lead 10 min)."""
    found = []
    for seed in range(40, 61):
        a = detect_drift(generate_parts(SimConfig(seed=seed)).parts).alerts[0]
        assert a["leading_signal"] in ("vib_rms", "none")
        if a["leading_signal"] == "vib_rms":
            assert 5 <= a["lead_min"] <= 20, (seed, a["lead_min"])
            found.append(seed)
    assert len(found) >= 19, found


def test_plot_writes_png(ledger, tmp_path):
    from nirikshak.drift.plot import plot_drift
    conn, _ = ledger
    parts = load_parts(conn)
    out = plot_drift(parts, detect_drift(parts), tmp_path / "drift.png")
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
