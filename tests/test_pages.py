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
