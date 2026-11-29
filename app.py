"""Nirikshak dashboard (multi-page).

    streamlit run app.py

Pages live in views/. All data comes from nirikshak/data_source.py: the Quality Ledger (SQLite),
its alerts / complaints / reports_8d tables, the drift engine and the agents. Set NIRIKSHAK_DB to
use another ledger file. If demo/ledger.db exists (hosted demo bundle), it is the default ledger and
replay mode (NIRIKSHAK_DEMO_REPLAY=1) is on by default. Fonts are self-hosted (static/fonts); the app needs no network.
"""
from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

# Hosted demo (folder built by scripts/build_demo.py, e.g. on Streamlit Community Cloud): when the bundled
# demo ledger is present, default to replay mode (no LLM calls) on that ledger. No secrets needed; an env
# var that is already set (NIRIKSHAK_DEMO_REPLAY=0, another NIRIKSHAK_DB) still wins.
_DEMO_DB = Path(__file__).resolve().parent / "demo" / "ledger.db"
if _DEMO_DB.exists():
    os.environ.setdefault("NIRIKSHAK_DEMO_REPLAY", "1")
    os.environ.setdefault("NIRIKSHAK_DB", str(_DEMO_DB))

from nirikshak.ui import state, theme  # noqa: E402  (after the demo defaults above)

st.set_page_config(page_title="Nirikshak", page_icon=str(Path(__file__).parent / "static" / "favicon.png"), layout="wide",
                   initial_sidebar_state="expanded")
theme.inject()

ENGINE_ERROR = state.boot()

pages = [st.Page(path, title=title, icon=icon, default=(i == 0))
         for i, (path, (title, icon)) in enumerate(theme.PAGES.items())]
page = st.navigation(pages, position="hidden")

# Sidebar section switch (Supplier / OEM): a click goes to that section's first page; otherwise the
# switch follows the page being shown (set before the widget is drawn).
path = next(p for p, (t, _) in theme.PAGES.items() if t == page.title)
section = theme.section_of(path)
if st.session_state.pop("_nav_changed", False) and st.session_state.get("nav_section") not in (None, section):
    st.switch_page(theme.SECTIONS[st.session_state.nav_section][0])
st.session_state.nav_section = section

rec = state.recipe()
model, llm_ok = state.llm_status()
model_line = f"{theme.model_name(rec['model'])} · {rec['station_recipe']}"
if state.demo_replay():
    theme.sidebar(model_line, "Demo replay: precomputed scores, no LLM calls", False,
                  status="Investigate: recorded run or template", where="Hosted demo", section=section)
else:
    theme.sidebar(model_line, f"{model} via Ollama", llm_ok, section=section)
theme.active_nav(path)

if ENGINE_ERROR:
    st.error(f"Drift engine did not run: {ENGINE_ERROR}")

page.run()
state.footer()
