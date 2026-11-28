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
