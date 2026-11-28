import numpy as np

from nirikshak.ledger import connect, verify_chain
from nirikshak.simulate.shift import SimConfig, generate_parts, simulate_shift


def _by_lot(parts, key):
    out = {}
    for p in parts:
        out.setdefault(p["lot_id"], []).append(p[key])
    return {k: np.array(v) for k, v in out.items()}


def test_shape_and_ids():
    parts = generate_parts().parts
    assert len(parts) == 500
    assert {p["lot_id"] for p in parts} == {"L45", "L46", "L47", "L48"}
    assert len({p["part_id"] for p in parts}) == 500
    assert parts[0]["part_id"] == "L45-0001"
    assert all(p["verdict"] == ("REJECT" if p["score"] >= 0.55 else "PASS") for p in parts)


def test_deterministic():
    assert generate_parts(SimConfig(seed=3)).parts == generate_parts(SimConfig(seed=3)).parts


def test_l47_drifts_and_vibration_leads_by_10_min():
    res = generate_parts()
    scores = _by_lot(res.parts, "score")
    assert scores["L47"].mean() > max(scores[l].mean() for l in ("L45", "L46", "L48")) + 0.05
    t = res.truth
    from datetime import datetime
    lead = datetime.fromisoformat(t["score_onset_ts"]) - datetime.fromisoformat(t["vib_onset_ts"])
    assert lead.total_seconds() == 600
    vib = np.array([p["vib_rms"] for p in res.parts])
    assert vib[t["vib_onset_idx"]: t["score_onset_idx"]].mean() > vib[:250].mean()


def test_current_and_temp_stay_normal():
    parts = generate_parts().parts
    for key in ("current_a", "temp_c"):
        v = _by_lot(parts, key)
        base = np.concatenate([v["L45"], v["L46"]])
        se = base.std() / np.sqrt(len(v["L47"]))
        assert abs(v["L47"].mean() - base.mean()) < 4 * se, key


def test_writes_through_ledger():
    conn = connect(":memory:")
    simulate_shift(conn)
    assert conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 500
    assert verify_chain(conn) == (True, None)
