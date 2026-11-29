"""Cached reads from data_source, shared by every page. Cache keys include the ledger path and
its modification time, so a new complaint, 8D draft or sign-off shows up on the next rerun."""
from __future__ import annotations

import os

import streamlit as st

from nirikshak import data_source as ds


def ledger_key() -> tuple[str, float]:
    p = ds.db_path()
    return str(p), (os.path.getmtime(p) if p.exists() else 0.0)


@st.cache_data(show_spinner=False, max_entries=8)
def _boot(key: tuple[str, float]) -> str | None:
    return ds.ensure_ledger()


def boot() -> str | None:
    """ensure_ledger() once per ledger file (seeds an empty ledger, runs the drift engine)."""
    return _boot((ledger_key()[0], 0.0))


@st.cache_data(show_spinner=False, max_entries=8)
def parts(key):
    return ds.load_parts()


@st.cache_data(show_spinner=False, max_entries=8)
def alerts(key):
    return ds.load_alerts()


@st.cache_data(show_spinner=False, max_entries=8)
def summary(key):
    return ds.alert_summary()


@st.cache_data(show_spinner=False, max_entries=8)
def drift_summary(key):
    return ds.drift_summary()


@st.cache_data(show_spinner=False, max_entries=8)
def image_paths(key):
    return ds.load_image_paths()


@st.cache_data(show_spinner=False)
def recipe():
    return ds.recipe_info()


@st.cache_data(show_spinner=False)
def early_warning():
    return ds.early_warning()


@st.cache_data(show_spinner=False)
def defect_classes():
    return ds.defect_classes()


def demo_replay() -> bool:
    """NIRIKSHAK_DEMO_REPLAY=1 (hosted demo): no LLM calls at all; Investigate uses the recorded run or template."""
    return os.environ.get("NIRIKSHAK_DEMO_REPLAY") == "1"


@st.cache_data(show_spinner=False, ttl=30)
def llm_status() -> tuple[str, bool]:
    """(model name, Ollama answers with the model installed). Short timeout: never blocks a page.

    In demo replay mode Ollama is not contacted (returns not available)."""
    from nirikshak.agents.llm import OllamaClient
    c = OllamaClient()
    return c.model, (False if demo_replay() else c.available(timeout=0.5))


def footer() -> None:
    """Dataset attribution + licence note; pages call it before any st.stop(), app.py after the page."""
    from nirikshak.ui import theme
    theme.footer("Images in the hosted demo are resized copies; image_sha256 in the ledger is the hash of the "
                 "original file." if demo_replay() else "")


def verify():
    """verify_chain on the real ledger (not cached: it is the point of the check)."""
    return ds.verify_ledger()


@st.cache_data(show_spinner=False, max_entries=8)
def sensor_baselines(key):
    return ds.sensor_baselines()


@st.cache_data(show_spinner=False, max_entries=8)
def labels(key):
    return ds.load_labels()


@st.cache_data(show_spinner=False, max_entries=512)
def thumb(path: str, size: int = 160) -> str | None:
    """Small JPEG data URI of an image file (for HTML thumbnails), or None if the file is missing."""
    import base64
    import io

    from PIL import Image
    full = ds.ROOT / path
    if not full.exists():
        return None
    im = Image.open(full).convert("RGB")
    im.thumbnail((size, size))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def replay_state(total: int) -> None:
    """Replay cursor (parts shown so far), play flag and speed, shared by every page."""
    ss = st.session_state
    ss.setdefault("cursor", min(120, total))
    ss.setdefault("playing", False)
    ss.setdefault("speed", 5)
    ss.setdefault("view", "Heatmap overlay")
