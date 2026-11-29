"""OEM portal: simulated suppliers, per-supplier ledgers, quality passports, OEM view page."""
import json
import shutil
import sqlite3

import numpy as np
import pytest

from nirikshak.ledger import connect, verify_chain
from nirikshak.oem import passport as pp
from nirikshak.oem import suppliers as sup
from nirikshak.simulate.shift import SimConfig, generate_parts

EXPECTED_SIGNAL = {"a": "vib_rms", "b": "temp_c", "c": None, "d": "current_a"}


# --- simulator scenarios ------------------------------------------------------------------

def test_default_simulation_unchanged_by_drift_signal_option():
    a = generate_parts(SimConfig())
    b = generate_parts(SimConfig(drift_signal="vib_rms"))
    assert a.parts == b.parts and a.labels == b.labels


@pytest.mark.parametrize("signal", ["temp_c", "current_a"])
def test_drift_signal_moves_only_that_sensor(signal):
    cfg = SimConfig(drift_signal=signal)
    res = generate_parts(cfg)
    base = generate_parts(SimConfig())
    lot = [p for p in res.parts if p["lot_id"] == cfg.drift_lot]
    blot = [p for p in base.parts if p["lot_id"] == cfg.drift_lot]
    tail = slice(-20, None)       # end of the drift lot: the ramp is at its top
    for s in ("vib_rms", "temp_c", "current_a"):
        mean = np.mean([p[s] for p in lot[tail]])
        normal = {"vib_rms": cfg.vib_mean, "temp_c": cfg.temp_mean, "current_a": cfg.current_mean}[s]
        sd = {"vib_rms": cfg.vib_sd, "temp_c": cfg.temp_sd, "current_a": cfg.current_sd}[s]
        if s == signal:
            assert mean > normal + 5 * sd
        else:
            assert abs(mean - normal) < 3 * sd
    assert [p["score"] for p in lot] == [p["score"] for p in blot]      # same images, only sensors differ
    assert res.truth["drift_signal"] == signal


def test_bad_drift_signal_rejected():
    with pytest.raises(ValueError, match="drift_signal"):
        generate_parts(SimConfig(drift_signal="pressure"))


# --- supplier build -------------------------------------------------------------------------

def test_suppliers_have_own_chains_alerts_and_signed_8ds(suppliers):
    from nirikshak.drift import engine
    for s in sup.SUPPLIERS:
        conn = connect(sup.ledger_path(s))
        assert verify_chain(conn).ok
        alerts = [dict(r) for r in conn.execute("SELECT * FROM alerts")]
        sig = EXPECTED_SIGNAL[s.key]
        if sig is None:
            assert alerts == [] and conn.execute("SELECT COUNT(*) FROM reports_8d").fetchone()[0] == 0
        else:
            assert [a["leading_signal"] for a in alerts] == [sig]
            assert alerts[0]["lot_id"] == s.config().drift_lot
            r = conn.execute("SELECT json, signed_by FROM reports_8d").fetchone()
            assert r["signed_by"] == sup.SIGNER
            rep = json.loads(r["json"])
            assert rep["evidence"]["drift_window"]["leading_signal"] == sig
        assert "(simulated)" in s.name
        conn.close()
    heads = {connect(sup.ledger_path(s)).execute("SELECT row_hash FROM parts ORDER BY seq DESC").fetchone()[0]
             for s in sup.SUPPLIERS}
    assert len(heads) == 4                                       # four different chains


def test_supplier_a_is_the_lot47_case():
    """Supplier A replays the default shift: same rows and hashes as the dashboard's own simulation."""
    assert sup.BY_KEY["a"].config() == SimConfig()


def test_signal_templates_match_the_leading_signal(suppliers):
    for key, cat, word in (("b", "machine - coolant / thermal", "temperature"),
                           ("d", "machine - tool wear", "motor current")):
        r = connect(sup.ledger_path(key)).execute("SELECT json FROM reports_8d").fetchone()
        rep = json.loads(r[0])
        d4 = rep["D4_root_cause"]
        assert d4["root_cause_category"] == cat
        assert "clamp" not in d4["statement"].lower() and word in d4["statement"].lower()
        assert "clamp" not in json.dumps(rep["D5_corrective_action"]).lower()
        assert all("vibration" not in w.lower() for w in d4["five_why"])


def test_rebuild_keeps_kb_and_adds_nothing(suppliers):
    from nirikshak.oem import kb
    n = len(kb.entries(kb.open_kb()))
    assert sup.is_built()
    sup.build(fresh=False)
    assert len(kb.entries(kb.open_kb())) == n


# --- passports ------------------------------------------------------------------------------

def test_passport_counts_come_from_the_ledger(suppliers):
    path = sup.ledger_path("a")
    p = pp.passport_for(path, sup.BY_KEY["a"].name, "L47")
    c = sqlite3.connect(path)
    n, rej = c.execute("SELECT COUNT(*), SUM(verdict = 'REJECT') FROM parts WHERE lot_id = 'L47'").fetchone()
    real = c.execute("SELECT COUNT(*) FROM parts p WHERE lot_id = 'L47' AND verdict = 'REJECT' AND "
                     "(SELECT label FROM labels l WHERE l.part_id = p.part_id ORDER BY seq DESC LIMIT 1) = "
                     "'real_defect'").fetchone()[0]
    head = c.execute("SELECT part_id, row_hash FROM parts WHERE lot_id = 'L47' ORDER BY seq DESC").fetchone()
    assert p["inspection"]["parts_inspected"] == n and p["inspection"]["inspected_100pct"]
    assert p["verdicts"] == {"pass": n - rej, "reject": rej}
    assert p["labels"]["confirmed_defects"] == real
    assert (p["ledger"]["lot_head_part"], p["ledger"]["lot_head_hash"]) == head
    assert len(p["drift_events"]) == 1 and p["eight_d"]["status"] == "signed"
    assert p["passport_hash"] == pp.passport_hash(p)
    assert pp.passport_for(path, "x", "L45")["drift_events"] == []


def test_passport_verifies_and_catches_tampering(suppliers, tmp_path):
    path = sup.ledger_path("a")
    p = pp.passport_for(path, sup.BY_KEY["a"].name, "L47")
    assert all(c.ok for c in pp.verify_passport(p, path))

    edited = json.loads(json.dumps(p))
    edited["labels"]["confirmed_defects"] -= 1                       # someone edits the file
    bad = {c.name for c in pp.verify_passport(edited, path) if not c.ok}
    assert bad == {"Passport file intact", "Confirmed defects"}

    copy = tmp_path / "tampered.db"
    shutil.copyfile(path, copy)
    c = sqlite3.connect(copy)
    c.execute("UPDATE parts SET score = 0.01 WHERE part_id = 'L47-0100'")
    c.commit()
    c.close()
    checks = {c.name: c for c in pp.verify_passport(p, copy)}
    assert not checks["Ledger hash chains verify"].ok
    assert not checks["Lot rows re-hashed"].ok and "L47-0100" in checks["Lot rows re-hashed"].detail
    assert checks["Passport file intact"].ok


def test_passport_8d_status_and_gaps(suppliers, tmp_path):
    copy = tmp_path / "c.db"
    shutil.copyfile(sup.ledger_path("c"), copy)
    conn = connect(copy)
    assert pp.passport_for(copy, "C", "L31")["eight_d"]["status"] == "none"
    cid = conn.execute("INSERT INTO complaints (ts, text, lot_id) VALUES ('2026-11-29', 't', 'L31')").lastrowid
    conn.execute("INSERT INTO reports_8d (complaint_id, json) VALUES (?, ?)", (cid, json.dumps({"report_id": "R1"})))
    e = pp.passport_for(copy, "C", "L31")["eight_d"]
    assert (e["status"], e["report_ref"]) == ("draft", "R1")
    assert pp.supplier_summary(copy, "C")["status"] == "draft"
    conn.execute("DELETE FROM parts WHERE part_id = 'L32-0007'")    # a missing serial = not 100% inspected
    p = pp.passport_for(copy, "C", "L32")
    assert not p["inspection"]["inspected_100pct"]
    s = pp.supplier_summary(copy, "C")
    assert not s["inspected_100pct"] and s["status"] == "chain"      # the deletion also breaks the chain


def test_supplier_summaries(suppliers):
    rows = {s.key: pp.supplier_summary(sup.ledger_path(s), s.name) for s in sup.SUPPLIERS}
    assert rows["c"]["status"] == "clean" and rows["c"]["drift_events"] == 0
    for k in "abd":
        assert rows[k]["status"] == "closed" and rows[k]["open_alerts"] == 0 and rows[k]["drift_events"] == 1
    assert all(r["chain_ok"] and r["inspected_100pct"] and r["n_lots"] == 4 for r in rows.values())


def test_passport_pdf(suppliers):
    p = pp.passport_for(sup.ledger_path("b"), sup.BY_KEY["b"].name, "L14")
    pdf = pp.passport_pdf(p)
    assert pdf[:5] == b"%PDF-" and len(pdf) > 1500


# --- pages --------------------------------------------------------------------------------------

def test_oem_view_page(ledger, suppliers):
    from tests.test_pages import app, html_text
    at = app("views/oem.py")
    assert not at.exception
    text = html_text(at)
    for s in sup.SUPPLIERS:
        assert s.name in text
    rows = {s.key: pp.supplier_summary(sup.ledger_path(s), s.name) for s in sup.SUPPLIERS}
    assert f"{sum(r['parts'] for r in rows.values())}" in text
    assert "4 of 4 ledger chains intact" in text and "Clean" in text and "Drift closed · 8D signed" in text
    assert {d.label for d in at.get("download_button")} == {"Export JSON", "Export PDF"}
    assert at.session_state.nav_section == "OEM"
    at.button(key="pp_verify_btn").click().run()
    assert not at.exception
    assert "Lot L47 passport: verified, matches the ledger" in html_text(at)

    at.session_state["oem_supplier"] = sup.BY_KEY["c"].name     # click another supplier
    at.run()
    text = html_text(at)
    assert not at.exception and "Lot L30 · Demo supplier C (simulated)" in text


def test_sidebar_section_switch(ledger, suppliers):
    from tests.test_pages import app, html_text
    at = app()
    assert at.session_state.nav_section == "Supplier"
    links = lambda: [p.proto.label for p in at.sidebar.get("page_link")]
    assert "OEM view" not in links() and "Overview" in links()
    at.button_group(key="nav_section").set_value("OEM").run()       # click "OEM" in the switch
    assert not at.exception
    assert at.session_state.nav_section == "OEM"
    assert links() == ["OEM view", "Failure patterns"]
    assert "Supplier quality" in html_text(at)                        # landed on the OEM view
    at.button_group(key="nav_section").set_value("Supplier").run()
    assert links()[0] == "Overview" and "Quality overview" in html_text(at)
