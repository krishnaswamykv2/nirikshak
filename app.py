"""Nirikshak dashboard (multi-page).

    streamlit run app.py

Pages live in views/. All data comes from nirikshak/data_source.py: the Quality Ledger (SQLite),
its alerts / complaints / reports_8d tables, the drift engine and the agents. Set NIRIKSHAK_DB to
use another ledger file. Fonts are self-hosted (static/fonts); the app needs no network.
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from nirikshak.ui import state, theme

st.set_page_config(page_title="Nirikshak", page_icon=str(Path(__file__).parent / "static" / "favicon.png"), layout="wide",
                   initial_sidebar_state="expanded")
theme.inject()

ENGINE_ERROR = state.boot()

pages = [st.Page(path, title=title, icon=icon, default=(i == 0))
         for i, (path, (title, icon)) in enumerate(theme.PAGES.items())]
page = st.navigation(pages, position="hidden")

rec = state.recipe()
model, llm_ok = state.llm_status()
model_line = f"{theme.model_name(rec['model'])} · {rec['station_recipe']}"
if state.demo_replay():
    theme.sidebar(model_line, "Demo replay: precomputed scores, no LLM calls", False,
                  status="Investigate: recorded run or template", where="Hosted demo")
else:
    theme.sidebar(model_line, f"{model} via Ollama", llm_ok)
theme.active_nav(next(p for p, (t, _) in theme.PAGES.items() if t == page.title))

if ENGINE_ERROR:
    st.error(f"Drift engine did not run: {ENGINE_ERROR}")

page.run()
state.footer()
