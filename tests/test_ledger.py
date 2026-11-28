from nirikshak.ledger import append_part, connect, verify_chain


def _part(i, score=0.3):
    return {"part_id": f"L01-{i:04d}", "lot_id": "L01", "recipe": "metal_nut",
            "ts": f"2026-11-30T06:00:{i:02d}", "shift": "A", "image_sha256": "ab" * 32,
            "score": score, "verdict": "PASS", "vib_rms": 1.8, "current_a": 4.2, "temp_c": 41.0}


def _ledger(n=5):
    conn = connect(":memory:")
    for i in range(n):
        append_part(conn, _part(i))
    return conn


def test_chain_links_and_verifies():
    conn = _ledger()
    rows = conn.execute("SELECT prev_hash, row_hash FROM parts ORDER BY seq").fetchall()
    assert rows[0]["prev_hash"] == "GENESIS"
    assert all(rows[i]["prev_hash"] == rows[i - 1]["row_hash"] for i in range(1, len(rows)))
    assert verify_chain(conn) == (True, None)


def test_edit_is_detected():
    conn = _ledger()
    conn.execute("UPDATE parts SET score = 0.1 WHERE part_id = 'L01-0002'")
    assert verify_chain(conn) == (False, "L01-0002")


def test_deleted_row_is_detected():
    conn = _ledger()
    conn.execute("DELETE FROM parts WHERE part_id = 'L01-0002'")
    assert verify_chain(conn) == (False, "L01-0003")


def test_missing_field_rejected():
    conn = connect(":memory:")
    bad = _part(0)
    del bad["score"]
    try:
        append_part(conn, bad)
    except ValueError:
        return
    raise AssertionError("expected ValueError")
