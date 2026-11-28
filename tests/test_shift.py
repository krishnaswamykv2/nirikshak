from datetime import datetime

import numpy as np

from nirikshak.inspect.recipe import load_recipe, load_scores
from nirikshak.ledger import connect, verify_chain
from nirikshak.simulate.shift import SimConfig, generate_parts, simulate_shift

SNAP = {r["image_sha256"]: r for r in load_scores("screw")}
THR = load_recipe("screw")["threshold"]


def _by_lot(parts, key):
    out = {}
    for p in parts:
        out.setdefault(p["lot_id"], []).append(p[key])
    return {k: np.array(v) for k, v in out.items()}


def test_shape_ids_and_threshold_from_recipe():
    parts = generate_parts().parts
    assert len(parts) == 500
    assert {p["lot_id"] for p in parts} == {"L45", "L46", "L47", "L48"}
    assert len({p["part_id"] for p in parts}) == 500
    assert parts[0]["part_id"] == "L45-0001"
    assert SimConfig().threshold == THR
    assert all(p["verdict"] == ("REJECT" if p["score"] >= THR else "PASS") for p in parts)
    assert {p["recipe"] for p in parts} == {"screw"}


def test_every_part_is_a_real_test_image():
    """Score, image path, image hash and heatmap all come from one row of the real-score snapshot."""
    for p in generate_parts().parts:
        img = SNAP[p["image_sha256"]]
        assert (p["image_path"], p["score"], p["heatmap_path"]) == (
            img["image_path"], img["score"], img["heatmap_path"])
        assert p["image_path"].startswith("data/MVTecAD/screw/test/")


def test_deterministic():
    assert generate_parts(SimConfig(seed=3)).parts == generate_parts(SimConfig(seed=3)).parts


def test_normal_lots_are_good_images_at_the_measured_false_reject_rate():
    parts = generate_parts().parts
    normal = [p for p in parts if p["lot_id"] != "L47"]
    assert all(SNAP[p["image_sha256"]]["true_label"] == 0 for p in normal)
    frr = np.mean([p["verdict"] == "REJECT" for p in normal])
    measured = load_recipe("screw")["metrics"]["false_reject_rate_good"]   # 8/41 on the test set
    assert abs(frr - measured) < 0.07, (frr, measured)


def test_l47_creeps_then_defects_mostly_threads_and_vibration_leads_by_10_min():
    res = generate_parts()
    t = res.truth
    lead = datetime.fromisoformat(t["score_onset_ts"]) - datetime.fromisoformat(t["vib_onset_ts"])
    assert lead.total_seconds() == 600
    parts = res.parts
    vib = np.array([p["vib_rms"] for p in parts])
    assert vib[t["vib_onset_idx"]: t["score_onset_idx"]].mean() > vib[:250].mean()
    # PASS scores creep up after the score onset, before any defective image appears
    creep = [p["score"] for p in parts[t["score_onset_idx"]: t["defect_onset_idx"]] if p["verdict"] == "PASS"]
    base = [p["score"] for p in parts[:250] if p["verdict"] == "PASS"]
    assert np.mean(creep) > np.mean(base) + 0.03
    defects = [(i, SNAP[p["image_sha256"]]["defect_type"]) for i, p in enumerate(parts)
               if SNAP[p["image_sha256"]]["true_label"] == 1]
    assert defects and all(t["defect_onset_idx"] <= i <= t["drift_end_idx"] for i, _ in defects)
    n_thread = sum(d in ("thread_side", "thread_top") for _, d in defects)
    assert n_thread / len(defects) >= 0.6


def test_current_and_temp_stay_normal():
    parts = generate_parts().parts
    for key in ("current_a", "temp_c"):
        v = _by_lot(parts, key)
        base = np.concatenate([v["L45"], v["L46"]])
        se = base.std() / np.sqrt(len(v["L47"]))
        assert abs(v["L47"].mean() - base.mean()) < 4 * se, key


def test_writes_through_ledger_with_image_path():
    conn = connect(":memory:")
    res = simulate_shift(conn)
    assert conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 500
    row = dict(conn.execute("SELECT * FROM parts WHERE part_id = 'L47-0100'").fetchone())
    p = next(p for p in res.parts if p["part_id"] == "L47-0100")
    assert (row["image_path"], row["image_sha256"], row["heatmap_path"], row["score"]) == (
        p["image_path"], p["image_sha256"], p["heatmap_path"], p["score"])
    assert verify_chain(conn).ok
    conn.execute("UPDATE parts SET image_path = 'data/other.png' WHERE part_id = 'L47-0100'")
    bad = verify_chain(conn)
    assert not bad.ok and bad.bad_part_id == "L47-0100"     # image_path is covered by row_hash


def test_rejects_are_labelled_real_defect_or_false_alarm():
    conn = connect(":memory:")
    res = simulate_shift(conn)
    rows = conn.execute("SELECT part_id, label, labelled_by, prev_hash FROM labels ORDER BY seq").fetchall()
    rejected = {r[0] for r in conn.execute("SELECT part_id FROM parts WHERE verdict = 'REJECT'")}
    assert {r["part_id"] for r in rows} == rejected
    assert rows[0]["prev_hash"] == "GENESIS"
    by_id = {p["part_id"]: p for p in res.parts}
    for r in rows:
        defective = SNAP[by_id[r["part_id"]]["image_sha256"]]["true_label"] == 1
        assert r["label"] == ("real_defect" if defective else "false_alarm")
    assert {r["label"] for r in rows} == {"real_defect", "false_alarm"}
    assert verify_chain(conn).rows_checked == 500 + len(rows)
    conn.execute("UPDATE labels SET label = CASE label WHEN 'real_defect' THEN 'false_alarm' "
                 "ELSE 'real_defect' END WHERE seq = 1")
    bad = verify_chain(conn)
    assert not bad.ok and bad.table == "labels"


def test_no_operator_label_column_on_parts():
    assert all("operator_label" not in p for p in generate_parts().parts)
