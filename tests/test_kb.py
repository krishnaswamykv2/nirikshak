"""Failure-pattern knowledge base: hash-chained kb table, seeds, Python pattern matching, pages, agent context."""
import sqlite3
from collections import Counter

import pytest

from nirikshak import data_source as ds
from nirikshak.oem import kb
from nirikshak.oem import suppliers as sup

COMPLAINT = "Lot 47: 3 screws with damaged threads"


def _entries():
    conn = kb.open_kb()
    try:
        return kb.entries(conn)
    finally:
        conn.close()


def test_seeds_are_archive_plus_one_per_drift_supplier(suppliers):
    es = _entries()
    archive = [e for e in es if e["supplier"] == kb.ARCHIVE]
    assert sorted(e["report_ref"] for e in archive) == ["8D-2025-014", "8D-2025-022", "8D-2026-003", "8D-2026-009"]
    seeded = [e for e in es if e["source"] == sup.SEED_SOURCE]
    assert sorted(e["supplier"] for e in seeded) == sorted(s.name for s in sup.SUPPLIERS if s.complaint)
    assert len(es) == 7 and all(e["synthetic"] == 1 for e in es)
    by_sup = {e["supplier"]: e for e in seeded}
    assert by_sup[sup.BY_KEY["a"].name]["leading_signal"] == "vib_rms"
    assert by_sup[sup.BY_KEY["b"].name]["leading_signal"] == "temp_c"
    assert by_sup[sup.BY_KEY["d"].name]["leading_signal"] == "current_a"
    for e in seeded:   # defect types are the supplier ledger's confirmed rejects in the drift window
        with ds.using_db(sup.ledger_path(next(s for s in sup.SUPPLIERS if s.name == e["supplier"]))):
            types = ds.alert_summary(e["lot_id"])["defect_types"]
        assert e["defect_types"] == ", ".join(f"{t} x{n}" for t, n in types.items())
        assert e["defect_family"] == kb.family_of(types)


def test_kb_chain_verifies_and_detects_edits(suppliers):
    conn = kb.open_kb()
    assert kb.verify_kb(conn).ok and kb.verify_kb(conn).rows_checked == 7
    rows = kb.entries(conn)
    assert rows[0]["prev_hash"] == "GENESIS"
    assert all(b["prev_hash"] == a["row_hash"] for a, b in zip(rows, rows[1:]))
    conn.execute("UPDATE kb SET root_cause_category = 'operator error' WHERE entry_id = 'KB-0005'")
    r = kb.verify_kb(conn)
    assert not r.ok and r.bad_part_id == "KB-0005" and r.table == "kb" and "edited" in r.reason
    conn.close()


def test_append_entry_links_to_head(tmp_path):
    conn = kb.connect(tmp_path / "kb.db")
    f = dict(supplier="S", lot_id="L1", report_ref="R1", leading_signal="vib_rms", defect_types="thread_top x1",
             defect_family="thread damage", root_cause_category="c", corrective_action="a", date="2026-11-29",
             synthetic=False, source="test")
    h1 = kb.append_entry(conn, **f)
    h2 = kb.append_entry(conn, **{**f, "report_ref": "R2"})
    rows = kb.entries(conn)
    assert [r["entry_id"] for r in rows] == ["KB-0001", "KB-0002"]
    assert rows[1]["prev_hash"] == h1 and rows[1]["row_hash"] == h2 and kb.verify_kb(conn).ok
    with pytest.raises(ValueError, match="unknown kb fields"):
        kb.append_entry(conn, **f, extra=1)
    with pytest.raises(ValueError, match="missing"):
        kb.append_entry(conn, **{**f, "corrective_action": ""})


@pytest.mark.parametrize("counts, fam", [
    ({"thread_side": 6, "thread_top": 3, "manipulated_front": 2}, "thread damage"),
    ({"scratch_head": 8, "scratch_neck": 4, "thread_side": 3, "manipulated_front": 2}, "scratch / burr"),
    ({"manipulated_front": 1}, "deformation"),
    ({"thread_top": 1, "scratch_head": 1}, "thread damage"),          # tie: FAMILIES order
    ({}, "unknown"),
])
def test_family_of(counts, fam):
    assert kb.family_of(counts) == fam


@pytest.mark.parametrize("text, fam", [("crack / thread damage", "thread damage"),
                                       ("burr / scratch on head", "scratch / burr"),
                                       ("dimensional / thread out of spec", "thread damage"),
                                       ("surface scratch", "scratch / burr")])
def test_family_of_text(text, fam):
    assert kb.family_of_text(text) == fam


def test_patterns_are_computed_from_entries(suppliers):
    es = _entries()
    pats = kb.patterns(es)
    assert sum(p["n_entries"] for p in pats) == len(es)
    for p in pats:          # recount each pattern independently
        g = [e for e in es if (e["leading_signal"], e["defect_family"]) == (p["leading_signal"], p["defect_family"])]
        assert p["n_entries"] == len(g)
        assert p["n_cases"] == len({(e["supplier"], e["lot_id"] or e["report_ref"]) for e in g})
        assert p["suppliers"] == sorted({e["supplier"] for e in g} - {kb.ARCHIVE})
        top = Counter(e["root_cause_category"] for e in g).most_common(1)[0][1]
        assert p["root_cause_n"] == top
    by = {p["id"]: p for p in pats}
    refs = lambda pid: sorted(e["report_ref"] for e in by[pid]["entries"])
    assert "8D-2025-014" in refs("vib_rms|thread damage") and by["vib_rms|thread damage"]["suppliers"] == [
        sup.BY_KEY["a"].name]
    assert "8D-2026-003" in refs("temp_c|thread damage")
    assert "8D-2025-022" in refs("current_a|scratch / burr")
    assert refs("none|scratch / burr") == ["8D-2026-009"]
    assert by["vib_rms|thread damage"]["root_cause_category"] == "machine - fixture wear"


def test_match_and_seen_text(suppliers):
    es = _entries()
    p = kb.match("vib_rms", {"thread_side": 6, "thread_top": 3}, es)
    assert p["id"] == "vib_rms|thread damage"
    assert kb.seen_text(p) == f"seen {p['n_cases']} times across {p['n_suppliers']} supplier and the past 8D archive"
    assert kb.match("vib_rms", {"scratch_head": 3}, es) is None


def test_signing_in_dashboard_adds_kb_entry(ledger):
    before = _entries()
    inv = ds.investigate(COMPLAINT)
    ds.sign_report(inv.report_id, "A. Engineer")
    after = _entries()
    assert len(after) == len(before) + 1
    e = after[-1]
    s = ds.alert_summary("L47")
    assert (e["supplier"], e["lot_id"], e["report_ref"], e["synthetic"]) == (
        ds.DEFAULT_SUPPLIER, "L47", inv.report["report_id"], 0)
    assert e["leading_signal"] == s["leading_signal"] and e["defect_family"] == kb.family_of(s["defect_types"])
    assert e["root_cause_category"] == "machine - fixture wear"
    assert e["corrective_action"] == inv.report["D5_corrective_action"]["actions"][0]["action"]
    conn = kb.open_kb()
    assert kb.verify_kb(conn).ok
    conn.close()


def test_root_cause_agent_gets_the_known_pattern(ledger):
    from nirikshak.agents.graph import run_investigation
    from tests.test_agents import FakeLLM
    llm = FakeLLM()
    res = run_investigation(COMPLAINT, llm=llm)
    rc_call = next(c for c in llm.calls if c["step"] == "root_cause")
    user = rc_call["messages"][-1]["content"]
    p = kb.match("vib_rms", ds.alert_summary("L47")["defect_types"], _entries())
    assert "KNOWN PATTERN:" in user and p["label"] in user and p["root_cause_category"] in user
    kp = res.investigation.report["agents"]["known_pattern"]
    assert kp["id"] == p["id"] and kp["seen"] == kb.seen_text(p)
    assert res.mode == "live"


def test_complaints_page_shows_matched_pattern(ledger):
    from tests.test_pages import app, html_text
    at = app("views/complaints.py")
    at.button(key="investigate").click().run()
    assert not at.exception
    p = kb.match("vib_rms", ds.alert_summary("L47")["defect_types"], _entries())
    assert f"Matched known pattern:</b> {p['label']} ({kb.seen_text(p)})" in html_text(at)


def test_failure_patterns_page(ledger):
    from tests.test_pages import app, html_text
    at = app("views/patterns.py")
    assert not at.exception
    text = html_text(at)
    es = _entries()
    for p in kb.patterns(es):
        assert p["label"] in text
    assert f"Knowledge base · {len(es)} signed 8Ds · {len(es)} synthetic seeds" in text
    {b.label: b for b in at.button}["Verify KB chain"].click().run()
    assert f"KB chain intact · {len(es)} entries re-hashed" in html_text(at)
    at.session_state["kb_pattern"] = "Temperature + thread damage"
    at.run()
    assert not at.exception and "8D-2026-003" in html_text(at)
    assert "past 8D archive" in html_text(at) and "past 8d archive" not in html_text(at)
