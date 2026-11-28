import sqlite3

import pytest

from nirikshak.ledger import (
    GENESIS,
    LABEL_FIELDS,
    PART_FIELDS,
    append_label,
    append_part,
    compute_row_hash,
    connect,
    current_label,
    verify_chain,
)


def make_part(i: int, **overrides):
    part = dict(
        part_id=f"L47-{i:04d}",
        lot_id="L47",
        recipe="metal_nut",
        ts=f"2026-11-28T06:{i // 60:02d}:{i % 60:02d}.000+00:00",
        shift="A",
        image_sha256=f"{i:064x}",
        score=0.1 + i * 0.001,
        verdict="PASS",
        heatmap_path=f"outputs/heatmaps/L47-{i:04d}.png",
        vib_rms=0.42 + i * 0.0001,
        current_a=3.1,
        temp_c=41.5,
    )
    part.update(overrides)
    return part


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "ledger.db")
    yield c
    c.close()


@pytest.fixture
def filled(conn):
    for i in range(10):
        append_part(conn, **make_part(i))
    return conn


def test_all_tables_created(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"parts", "labels", "alerts", "complaints", "reports_8d"} <= names


def test_parts_has_no_operator_label_column(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(parts)")}
    assert "operator_label" not in cols


def test_first_row_links_to_genesis(conn):
    h = append_part(conn, **make_part(0))
    prev, stored = conn.execute("SELECT prev_hash, row_hash FROM parts").fetchone()
    assert prev == GENESIS
    assert stored == h
    assert len(h) == 64 and int(h, 16) >= 0


def test_rows_link_to_previous_row_hash(filled):
    rows = filled.execute("SELECT prev_hash, row_hash FROM parts ORDER BY seq").fetchall()
    for before, after in zip(rows, rows[1:]):
        assert after["prev_hash"] == before["row_hash"]


def test_row_hash_is_recomputable_from_stored_fields(filled):
    row = filled.execute("SELECT * FROM parts WHERE part_id = 'L47-0005'").fetchone()
    fields = {k: row[k] for k in PART_FIELDS}
    assert compute_row_hash(fields, row["prev_hash"]) == row["row_hash"]


def test_verify_chain_ok_on_empty_ledger(conn):
    report = verify_chain(conn)
    assert report.ok and report.rows_checked == 0


def test_verify_chain_ok_on_untouched_ledger(filled):
    report = verify_chain(filled)
    assert report.ok, report.reason
    assert report.rows_checked == 10


def test_direct_db_edit_is_detected(filled, tmp_path):
    """Someone opens the SQLite file with another tool and hides a reject."""
    assert verify_chain(filled).ok

    tamper = sqlite3.connect(tmp_path / "ledger.db")
    tamper.execute(
        "UPDATE parts SET score = 0.05, verdict = 'PASS' WHERE part_id = 'L47-0004'"
    )
    tamper.commit()
    tamper.close()

    report = verify_chain(filled)
    print(f"\nverify_chain after edit: {report}")
    assert not report.ok
    assert report.bad_part_id == "L47-0004"
    assert "row_hash mismatch" in report.reason
    assert report.rows_checked == 4  # rows 0-3 verified before the break


def test_edit_with_recomputed_row_hash_is_detected_at_next_row(filled):
    """A smarter attacker also rewrites the edited row's hash; the next link breaks."""
    row = filled.execute("SELECT * FROM parts WHERE part_id = 'L47-0004'").fetchone()
    fields = {k: row[k] for k in PART_FIELDS}
    fields["score"] = 0.05
    forged = compute_row_hash(fields, row["prev_hash"])
    filled.execute(
        "UPDATE parts SET score = ?, row_hash = ? WHERE part_id = 'L47-0004'",
        (0.05, forged),
    )

    report = verify_chain(filled)
    assert not report.ok
    assert report.bad_part_id == "L47-0005"
    assert "prev_hash link broken" in report.reason


def test_deleted_row_is_detected(filled):
    filled.execute("DELETE FROM parts WHERE part_id = 'L47-0007'")
    report = verify_chain(filled)
    assert not report.ok
    assert report.bad_part_id == "L47-0008"


def test_appending_after_verify_keeps_chain_valid(filled):
    append_part(filled, **make_part(10, verdict="REJECT", score=0.93, shift="B"))
    report = verify_chain(filled)
    assert report.ok and report.rows_checked == 11


def test_chain_survives_reopen(tmp_path):
    path = tmp_path / "ledger.db"
    c1 = connect(path)
    for i in range(3):
        append_part(c1, **make_part(i))
    c1.close()

    c2 = connect(path)
    append_part(c2, **make_part(3))
    report = verify_chain(c2)
    c2.close()
    assert report.ok and report.rows_checked == 4


def test_ts_defaults_to_now_when_missing(conn):
    part = make_part(0)
    del part["ts"]
    append_part(conn, **part)
    (ts,) = conn.execute("SELECT ts FROM parts").fetchone()
    assert ts.startswith("20") and "T" in ts
    assert verify_chain(conn).ok


@pytest.mark.parametrize(
    "override, message",
    [
        ({"verdict": "MAYBE"}, "verdict"),
        ({"shift": "D"}, "shift"),
        ({"operator_label": "real_defect"}, "unknown"),
        ({"score": None}, "missing"),
        ({"colour": "red"}, "unknown"),
    ],
)
def test_invalid_parts_are_rejected(conn, override, message):
    with pytest.raises(ValueError, match=message):
        append_part(conn, **make_part(0, **override))
    assert conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 0


def test_duplicate_part_id_rejected_and_chain_untouched(filled):
    with pytest.raises(sqlite3.IntegrityError):
        append_part(filled, **make_part(3))
    report = verify_chain(filled)
    assert report.ok and report.rows_checked == 10


# ---------------------------------------------------------------- labels


def test_label_chain_starts_at_genesis_and_links(filled):
    h1 = append_label(filled, "L47-0004", "real_defect", "op_ravi", ts="2026-11-28T07:00:00Z")
    h2 = append_label(filled, "L47-0006", "false_alarm", "op_ravi", ts="2026-11-28T07:01:00Z")
    rows = filled.execute("SELECT prev_hash, row_hash FROM labels ORDER BY seq").fetchall()
    assert rows[0]["prev_hash"] == GENESIS and rows[0]["row_hash"] == h1
    assert rows[1]["prev_hash"] == h1 and rows[1]["row_hash"] == h2
    row = filled.execute("SELECT * FROM labels WHERE seq = 2").fetchone()
    assert compute_row_hash({k: row[k] for k in LABEL_FIELDS}, row["prev_hash"], LABEL_FIELDS) == h2


def test_labelling_does_not_touch_parts_chain(filled):
    before = filled.execute("SELECT row_hash FROM parts ORDER BY seq").fetchall()
    append_label(filled, "L47-0004", "real_defect", "op_ravi")
    after = filled.execute("SELECT row_hash FROM parts ORDER BY seq").fetchall()
    assert [r[0] for r in before] == [r[0] for r in after]
    report = verify_chain(filled)
    assert report.ok and report.rows_checked == 11  # 10 parts + 1 label


def test_correction_is_a_new_row_and_latest_wins(filled):
    assert current_label(filled, "L47-0004") is None
    append_label(filled, "L47-0004", "real_defect", "op_ravi")
    append_label(filled, "L47-0004", "false_alarm", "qe_meena")
    assert current_label(filled, "L47-0004") == "false_alarm"
    n = filled.execute("SELECT COUNT(*) FROM labels WHERE part_id = 'L47-0004'").fetchone()[0]
    assert n == 2  # history kept
    assert verify_chain(filled).ok


def test_label_for_unknown_part_rejected(filled):
    with pytest.raises(ValueError, match="no part"):
        append_label(filled, "L99-0001", "real_defect", "op_ravi")
    assert filled.execute("SELECT COUNT(*) FROM labels").fetchone()[0] == 0


@pytest.mark.parametrize(
    "label, by, message",
    [("dunno", "op_ravi", "label must be"), ("real_defect", None, "missing")],
)
def test_invalid_labels_rejected(filled, label, by, message):
    with pytest.raises(ValueError, match=message):
        append_label(filled, "L47-0004", label, by)


def test_direct_label_edit_is_detected(filled, tmp_path):
    """Someone flips a real defect to a false alarm with an SQLite tool."""
    append_label(filled, "L47-0004", "real_defect", "op_ravi")
    append_label(filled, "L47-0006", "real_defect", "op_ravi")
    assert verify_chain(filled).ok

    tamper = sqlite3.connect(tmp_path / "ledger.db")
    tamper.execute("UPDATE labels SET label = 'false_alarm' WHERE part_id = 'L47-0004'")
    tamper.commit()
    tamper.close()

    report = verify_chain(filled)
    print(f"\nverify_chain after label edit: {report}")
    assert not report.ok
    assert report.table == "labels"
    assert report.bad_part_id == "L47-0004"
    assert "row_hash mismatch" in report.reason
    assert report.rows_checked == 10  # all parts fine, broke at first label


def test_deleted_label_is_detected(filled):
    for pid in ("L47-0001", "L47-0002", "L47-0003"):
        append_label(filled, pid, "real_defect", "op_ravi")
    filled.execute("DELETE FROM labels WHERE part_id = 'L47-0002'")
    report = verify_chain(filled)
    assert not report.ok
    assert report.table == "labels" and report.bad_part_id == "L47-0003"
