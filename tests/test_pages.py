"""Smoke test per dashboard page (Streamlit AppTest on a copy of the seeded ledger)."""
from pathlib import Path

import pytest

from nirikshak import data_source as ds

ROOT = Path(__file__).resolve().parent.parent


def app(page: str | None = None):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90)
    at.run()
    if page:
        at.switch_page(page).run()
    return at


def html_text(at) -> str:
    """All st.html / markdown output of the run, as one string."""
    out = []
    for node in at.main:
        stack = [node]
        while stack:
            n = stack.pop()
            proto = getattr(n, "proto", None)
            body = getattr(proto, "body", None)
            if isinstance(body, str):
                out.append(body)
            stack.extend(getattr(n, "children", {}).values() if hasattr(n, "children") else [])
    return "\n".join(out)


def test_overview(ledger):
    at = app()
    assert not at.exception
    text = html_text(at)
    s = ds.alert_summary()
    assert f"Drift alert on Lot {s['lot']} at {s['alert_ts'][11:16]}" in text
    assert f"{s['n_suspects']} passed parts in the drift window are suspect" in text
    assert "Ledger chain intact" in text and str(ds.verify_ledger().rows_checked) in text
    assert f"{len(ds.load_parts())}" in text


def test_overview_shows_broken_chain(ledger):
    from nirikshak.ledger import connect
    connect(ledger).execute("UPDATE parts SET score = 0.01 WHERE part_id = 'L46-0050'")
    at = app()
    assert not at.exception
    assert "Ledger chain broken at L46-0050" in html_text(at)


def test_live_replay(ledger):
    at = app("views/live.py")
    assert not at.exception
    buttons = lambda: {b.label: b for b in at.button}
    assert {"Play", "Reset shift", "Skip to end"} <= set(buttons())
    buttons()["Reset shift"].click().run()
    assert at.session_state.cursor == 1 and "Drift alert #" not in html_text(at)
    buttons()["Skip to end"].click().run()          # was test_app_flow: alert shown after the shift
    assert not at.exception
    assert at.session_state.cursor == len(ds.load_parts())
    text = html_text(at)
    a = ds.load_alerts().iloc[0]
    assert f"Drift alert #{a['alert_id']} on lot {a['lot_id']} at {a['ts'][11:16]}" in text
    last = ds.load_parts().iloc[-1]
    assert last["part_id"] in text and f"{last['score']:.4f}" in text and last["verdict"] in text


def test_live_play_advances(ledger):
    at = app("views/live.py")
    start = at.session_state.cursor
    {b.label: b for b in at.button}["Play"].click().run()
    assert at.session_state.playing and not at.exception
    assert at.session_state.cursor == start + at.session_state.speed
    {b.label: b for b in at.button}["Pause"].click().run()
    assert not at.session_state.playing


def test_drift(ledger):
    at = app("views/drift.py")
    assert not at.exception
    s, d = ds.alert_summary(), ds.drift_summary()
    text = html_text(at)
    for t in (s["onset_ts"], s["alert_ts"], s["first_reject_ts"]):     # onset, alert, first confirmed reject
        assert t[11:16] in text
    assert f"alert limit {d['limit']:.3f}" in text and s["onset_part"] in text
    assert len(at.get("vega_lite_chart")) == 5            # overlay, raw score, 3 sensors


def test_complaints_investigate_and_sign(ledger):
    from nirikshak.ledger import connect
    conn = connect(ledger)
    conn.execute("DELETE FROM reports_8d")          # start without drafts: the page offers a new complaint
    at = app("views/complaints.py")
    assert not at.exception
    at.button(key="investigate").click().run()       # was test_app_flow: Investigate -> PDF download
    assert not at.exception
    assert len(at.get("download_button")) == 1
    r = dict(conn.execute("SELECT * FROM reports_8d ORDER BY report_id DESC").fetchone())
    assert r["signed_by"] is None
    text = html_text(at)
    rep = ds.get_report(r["report_id"])["report"]
    for i, step in enumerate(("TRACE", "ROOT CAUSE", "CONTAINMENT", "REPORT"), 1):
        assert f"{i} · {step}" in text
    tim = at.session_state.timings[r["report_id"]]                # real timings measured by the graph
    for k in ("facts", "trace", "fill_merge", "render_store", "total"):
        assert k in tim
    assert f"Complaint to PDF in {tim['total']:.1f} s" in text
    assert "facts: ledger" in text and "timing: ledger" in text and "template" in text
    n_sus = sum(c["verdict"] == "PASS" for c in rep["evidence"]["containment_list"])
    assert f"{n_sus} parts to quarantine" in text

    name = next(t for t in at.text_input if t.label == "Name")
    name.input("A. Engineer")
    at.get("form_submit_button")[0].click().run()
    assert not at.exception
    r = dict(conn.execute("SELECT * FROM reports_8d WHERE report_id = ?", (r["report_id"],)).fetchone())
    assert r["signed_by"] == "A. Engineer" and r["signed_at"]
    assert "Signed by A. Engineer" in html_text(at)


def test_complaints_without_evidence(ledger):
    at = app("views/complaints.py")
    next(t for t in at.text_input if t.label == "Complaint text").input("damaged threads, no lot given")
    at.button(key="investigate").click().run()
    assert not at.exception
    assert any("Could not find a lot" in w.value for w in at.warning)


def test_sign_report_refuses_on_broken_chain(ledger):
    from nirikshak.ledger import connect
    inv = ds.investigate("Lot 47: 3 screws with damaged threads")
    connect(ledger).execute("UPDATE parts SET score = 0.01 WHERE part_id = 'L46-0050'")
    with pytest.raises(ValueError, match="chain broken"):
        ds.sign_report(inv.report_id, "A. Engineer")
    with pytest.raises(ValueError, match="name is required"):
        ds.sign_report(inv.report_id, "  ")


def test_ledger_verify_and_tamper_demo(ledger):
    import hashlib
    before = hashlib.sha256(ledger.read_bytes()).hexdigest()
    at = app("views/ledger.py")
    assert not at.exception
    {b.label: b for b in at.button}["Verify chain"].click().run()
    v = ds.verify_ledger()
    text = html_text(at)
    assert "Chain intact" in text and f"{v.rows_checked} rows checked" in text
    target = ds.alert_summary()["first_reject_part"]
    {b.label: b for b in at.button}[f"Edit {target} on a copy"].click().run()
    assert not at.exception
    text = html_text(at)
    assert f"Result: chain broken at parts row {target}" in text and "Real ledger re-verified after the demo: intact" in text
    assert hashlib.sha256(ledger.read_bytes()).hexdigest() == before        # real ledger never written
    assert ds.verify_ledger().ok


def test_ledger_shows_broken_chain(ledger):            # was test_app_shows_broken_chain
    from nirikshak.ledger import connect
    connect(ledger).execute("UPDATE parts SET verdict = 'PASS' WHERE part_id = "
                            "(SELECT part_id FROM parts WHERE verdict = 'REJECT' LIMIT 1)")
    at = app("views/ledger.py")
    {b.label: b for b in at.button}["Verify chain"].click().run()
    assert not at.exception
    bad = ds.verify_ledger().first_bad_part
    assert f"Chain broken in parts at {bad}" in html_text(at)


def test_ledger_parts_filters(ledger):
    at = app("views/ledger.py")
    s = ds.alert_summary()
    lot = ds.load_parts().query("lot_id == @s['lot']")
    assert f"{len(lot)} rows · drift window" in html_text(at)
    at.session_state["ledger_filter"] = "Rejects"
    at.run()
    assert f"{int((lot['verdict'] == 'REJECT').sum())} rows" in html_text(at)
    at.session_state["ledger_filter"] = "Drift window"
    at.run()
    assert f"{s['n_window']} rows" in html_text(at)
