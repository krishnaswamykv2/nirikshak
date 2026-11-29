"""Look and feel of the dashboard (docs/design/*.html): CSS, sidebar, small HTML components.

Fonts are self-hosted in static/fonts (OFL) and served by Streamlit static serving
(.streamlit/config.toml: server.enableStaticServing), so nothing is fetched from the internet.
"""
from __future__ import annotations

import base64
from html import escape

import streamlit as st

PAGES = {   # path -> (title, material icon); order = sidebar order
    "views/overview.py": ("Overview", ":material/dashboard:"),
    "views/live.py": ("Live inspection", ":material/videocam:"),
    "views/drift.py": ("Drift & sensors", ":material/show_chart:"),
    "views/complaints.py": ("Complaints & 8D", ":material/description:"),
    "views/ledger.py": ("Evidence ledger", ":material/lock:"),
    "views/oem.py": ("OEM view", ":material/factory:"),
    "views/patterns.py": ("Failure patterns", ":material/hub:"),
}
SECTIONS = {   # sidebar section switch -> its pages (first = landing page)
    "Supplier": ["views/overview.py", "views/live.py", "views/drift.py", "views/complaints.py", "views/ledger.py"],
    "OEM": ["views/oem.py", "views/patterns.py"],
}


def section_of(path: str) -> str:
    return next(s for s, ps in SECTIONS.items() if path in ps)

C = {   # palette from the mockups
    "ink": "#1B2230", "grey": "#4E5767", "muted": "#3A4254", "line": "#E3E7EE", "line2": "#EEF1F5",
    "primary": "#3B3FD8", "navy": "#0D1220", "navy2": "#1C2340",
    "ok": "#0B6B44", "ok_bg": "#E6F7EF", "ok_mid": "#12A26B",
    "warn": "#B25E00", "warn_ink": "#7A3E00", "warn_bg": "#FFE9C7",
    "bad": "#C92A2A", "bad_ink": "#8F1D1D", "bad_bg": "#FDECEC", "bad_mid": "#E03131",
    "info_bg": "#EEF0FF", "neutral_bg": "#EEF0F4", "vib": "#E8890C", "defect": "#D6336C",
}

_FONT_FACES = """
@font-face{font-family:'Archivo';src:url('app/static/fonts/Archivo-Variable.ttf') format('truetype');
  font-weight:100 900;font-stretch:62% 125%;font-display:swap}
@font-face{font-family:'IBM Plex Sans';src:url('app/static/fonts/IBMPlexSans-Variable.ttf') format('truetype');
  font-weight:100 700;font-stretch:85% 100%;font-display:swap}
@font-face{font-family:'IBM Plex Mono';src:url('app/static/fonts/IBMPlexMono-Medium.ttf') format('truetype');
  font-weight:500;font-display:swap}
@font-face{font-family:'IBM Plex Mono';src:url('app/static/fonts/IBMPlexMono-SemiBold.ttf') format('truetype');
  font-weight:600;font-display:swap}
"""

CSS = _FONT_FACES + """
:root{--ink:#1B2230;--grey:#4E5767;--line:#E3E7EE;--primary:#3B3FD8}
html,body,.stApp{font-feature-settings:"tnum" 1}
.stApp{background:#EEF0F3}
[data-testid="stMain"]{background-color:#EEF0F3;background-image:radial-gradient(#D3D8E1 1px,transparent 1px);
  background-size:22px 22px}
[data-testid="stHeader"]{background:transparent}
[data-testid="stMainBlockContainer"]{max-width:1480px;padding:28px 36px 40px}
[data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"]{gap:18px}
.stApp p,.stApp li{font-family:'IBM Plex Sans',sans-serif}

/* ---------- sidebar ---------- */
[data-testid="stSidebar"]{background:#0D1220}
[data-testid="stSidebar"] [data-testid="stSidebarContent"]{padding:8px 4px}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"]{gap:4px}
[data-testid="stSidebarHeader"]{height:8px;min-height:8px;padding:0}
.nk-brand{display:flex;align-items:center;gap:10px;padding:4px 10px 22px}
.nk-brand .t{font:800 18px Archivo,sans-serif;color:#fff;letter-spacing:.14em;font-stretch:120%}
.nk-brand .s{font:500 11px Archivo,sans-serif;color:#8A93A8}
[data-testid="stSidebar"] [data-testid="stPageLink"] a{display:flex;align-items:center;gap:12px;padding:9px 14px;
  border-radius:8px;background:transparent;text-decoration:none}
[data-testid="stSidebar"] [data-testid="stPageLink"] a p{
  color:#AEB6C8;font:500 14px 'IBM Plex Sans',sans-serif}
[data-testid="stSidebar"] [data-testid="stPageLink"] a:hover{background:#151B2E}
[data-testid="stSidebar"] [data-testid="stPageLink"] a:hover :is(p,span){color:#fff}
[data-testid="stSidebar"] [data-testid="stPageLink"] a [data-testid="stIconMaterial"]{color:#AEB6C8;font-size:19px}
.nk-foot{margin-top:26px;display:flex;flex-direction:column;gap:10px;padding:14px;border-radius:10px;background:#151B2E}
.nk-foot .on{display:flex;align-items:center;gap:8px;font:600 12px 'IBM Plex Sans',sans-serif;color:#7EE2B8}
.nk-foot .on i{width:8px;height:8px;border-radius:50%;background:#34D399;display:inline-block}
.nk-foot .on.off{color:#F6C177}.nk-foot .on.off i{background:#E8890C}
.nk-foot .m{font:12px/1.5 Archivo,sans-serif;color:#8A93A8}
.st-key-nav_section{padding:0 6px 14px}
.st-key-nav_section [data-testid="stButtonGroup"]{width:100%}
.st-key-nav_section [data-testid="stButtonGroup"]>div{width:100%;display:flex}
.st-key-nav_section [data-testid="stButtonGroup"] button{flex:1 1 auto;min-width:max-content;padding:4px 12px;
  background:#151B2E;border-color:#252D45;min-height:34px}
.st-key-nav_section [data-testid="stButtonGroup"] button :is(p,div,span){overflow:visible;text-overflow:clip;
  white-space:nowrap;max-width:none}
.st-key-nav_section [data-testid="stButtonGroup"] button p{color:#AEB6C8;font-size:12px}
.st-key-nav_section [data-testid="stButtonGroup"] button[data-selected="true"]{background:#3B3FD8 !important;
  border-color:#3B3FD8 !important}
.st-key-nav_section [data-testid="stButtonGroup"] button[data-selected="true"] p{color:#fff}

/* ---------- type ---------- */
.lbl{font:600 11px/1.2 'IBM Plex Mono',monospace;letter-spacing:.08em;text-transform:uppercase;color:#4E5767}
.nk-h1{margin:6px 0 0;font:800 32px Archivo,sans-serif;letter-spacing:-.025em;font-stretch:112%;color:#1B2230}
.sec{font:13px/1.5 Archivo,sans-serif;color:#4E5767}
.big{font:700 38px Archivo,sans-serif;letter-spacing:-.02em;color:#1B2230;line-height:1.1}
.mono{font-family:'IBM Plex Mono',monospace}
.nk-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:16px}
.nk-pills{display:flex;flex-wrap:wrap;gap:10px;align-items:center}

/* ---------- pills ---------- */
.pill{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;
  font:600 12px 'IBM Plex Sans',sans-serif;white-space:nowrap}
.pill.ok{background:#E6F7EF;color:#0B6B44}.pill.info{background:#EEF0FF;color:#3B3FD8}
.pill.warn{background:#FFE9C7;color:#7A3E00}.pill.neutral{background:#EEF0F4;color:#3A4254}
.pill.bad{background:#FDECEC;color:#C92A2A}.pill.badlbl{background:#FDECEC;color:#8F1D1D}
.pill.sm{font-size:11px;padding:3px 9px}
.pill .dot{width:8px;height:8px;border-radius:50%;background:currentColor;display:inline-block}

/* ---------- cards ---------- */
.card,[class*="st-key-card"]{background:#fff;border:1px solid #E3E7EE;border-radius:12px;
  box-shadow:0 1px 2px rgba(13,18,32,.05),0 4px 14px rgba(13,18,32,.05)}
.card{padding:20px}
[class*="st-key-card"]{padding:20px}
.card.flush{padding:0;overflow:hidden}
.card-row{display:flex;justify-content:space-between;align-items:center;padding:18px 20px}

/* amber alert banner */
.st-key-banner{padding:18px 22px;border-radius:12px;background:#FFF6E5;border:1px solid #F6D79B}
.st-key-banner [data-testid="stHorizontalBlock"]{align-items:center}
.nk-banner{display:flex;gap:18px;align-items:flex-start}
.nk-banner .t{font:700 16px 'IBM Plex Sans',sans-serif;color:#7A3E00}
.nk-banner .d{font:14px/1.5 Archivo,sans-serif;color:#7A4A12;margin-top:4px}
[data-testid="stMain"] .st-key-banner [data-testid="stPageLink"] a{width:100%;justify-content:center;padding:11px 16px;border-radius:8px;
  border:1px solid #E0B36A;background:transparent}
[data-testid="stMain"] .st-key-banner [data-testid="stPageLink"] a :is(p,span){
  color:#7A3E00;font:600 14px 'IBM Plex Sans',sans-serif}
[data-testid="stMain"] .st-key-banner .st-key-hold [data-testid="stPageLink"] a{background:#B25E00;border-color:#B25E00}
[data-testid="stMain"] .st-key-banner .st-key-hold [data-testid="stPageLink"] a :is(p,span){color:#fff}

/* page links used as buttons in the main area */
[data-testid="stMain"] [data-testid="stElementContainer"]:has(> [data-testid="stPageLink"]){width:100%}
[data-testid="stMain"] [data-testid="stPageLink"] a{background:transparent;padding:4px 0}
[data-testid="stMain"] [data-testid="stPageLink"] a p{color:#3B3FD8;font:600 13px 'IBM Plex Sans',sans-serif}
[data-testid="stMain"] .st-key-cta [data-testid="stPageLink"] a{width:100%;justify-content:center;padding:12px 18px;
  border-radius:8px;background:#3B3FD8}
[data-testid="stMain"] .st-key-cta [data-testid="stPageLink"] a p{color:#fff;font-size:14px}

/* ---------- tables ---------- */
table.nk{width:100%;border-collapse:collapse}
table.nk td,table.nk th{padding:12px 16px;text-align:left;border-bottom:1px solid #EEF1F5;
  font:14px 'IBM Plex Sans',sans-serif;color:#1B2230;vertical-align:middle}
table.nk th{font:600 11px 'IBM Plex Mono',monospace;letter-spacing:.06em;text-transform:uppercase;color:#4E5767;
  background:#F8F9FB}
table.nk td:first-child{font-family:'IBM Plex Mono',monospace;font-size:13px}
table.nk td.sec{font-family:Archivo,sans-serif;color:#4E5767}
table.nk td.hash{font-family:'IBM Plex Mono',monospace;font-size:12px;color:#4E5767}
table.nk tr.warnrow{background:#FFFBF3}table.nk tr.badrow{background:#FFF8F8}
.tscroll{overflow-x:auto}

/* bars */
.bar{height:8px;border-radius:4px;background:#EEF0F4;margin-top:6px}
.bar>i{display:block;height:8px;border-radius:4px;background:#D6336C}

/* ---------- native widgets ---------- */
.stButton>button,.stDownloadButton>button,.stFormSubmitButton>button{
  font:600 14px 'IBM Plex Sans',sans-serif;border-radius:8px;padding:10px 16px;min-height:42px;box-shadow:none}
.stButton>button p,.stDownloadButton>button p,.stFormSubmitButton>button p{font:600 14px 'IBM Plex Sans',sans-serif}
button[data-testid="stBaseButton-secondary"],button[data-testid="stBaseButton-secondaryFormSubmit"]{
  background:#fff;border:1px solid #D5DAE3;color:#1B2230}
button[data-testid="stBaseButton-secondary"]:hover{border-color:#3B3FD8;color:#3B3FD8}
button[data-testid="stBaseButton-primary"],button[data-testid="stBaseButton-primaryFormSubmit"]{
  background:#3B3FD8;border:0;color:#fff}
button[data-testid="stBaseButton-primary"]:hover{background:#2A2DA8}
.st-key-dark button{background:#0D1220;border:0;color:#fff}
.st-key-dark button:hover{background:#1C2340;color:#fff}
.st-key-sign button{background:#0B6B44;border:0;color:#fff;width:100%}
.st-key-sign button:hover{background:#095A39;color:#fff}
.st-key-tamper button{background:#fff;border:1px solid #E03131;color:#C92A2A;width:100%}
.st-key-tamper button:hover{background:#FDECEC;color:#8F1D1D;border-color:#C92A2A}
[data-testid="stTextInput"] input,[data-testid="stTextArea"] textarea{font:500 15px 'IBM Plex Sans',sans-serif;
  color:#1B2230;padding:12px 14px}
[data-testid="stTextInput"] [data-baseweb="input"],[data-testid="stTextArea"] [data-baseweb="textarea"]{
  border:1px solid #D5DAE3;border-radius:8px;background:#fff}
[data-testid="stWidgetLabel"] p{font:600 11px 'IBM Plex Mono',monospace;letter-spacing:.08em;
  text-transform:uppercase;color:#4E5767}
[data-testid="stButtonGroup"] button{font:600 13px 'IBM Plex Sans',sans-serif;background:#fff;border-color:#D5DAE3}
[data-testid="stButtonGroup"] button p{font:600 13px 'IBM Plex Sans',sans-serif;color:#1B2230}
[data-testid="stButtonGroup"] button[data-selected="true"]{background:#1C2340 !important;border-color:#1C2340 !important}
[data-testid="stButtonGroup"] button[data-selected="true"] p{color:#fff}
[data-testid="stButtonGroup"] button[data-variant="pills"]{border-radius:999px;padding:4px 12px;min-height:30px}
[data-testid="stButtonGroup"] button[data-variant="pills"] p{font-size:12px}
[data-testid="stSelectbox"] [data-baseweb="select"]>div{border:1px solid #D5DAE3;background:#fff;border-radius:8px;
  font:500 14px 'IBM Plex Sans',sans-serif;min-height:42px}
[data-testid="stExpander"] details{background:#fff;border:1px solid #E3E7EE;border-radius:10px}
[data-testid="stAlert"]{border-radius:10px}
[data-testid="stImage"] img{border-radius:10px}
[data-testid="stVegaLiteChart"]{background:transparent}
"""

PILL_KINDS = {"ok", "info", "warn", "neutral", "bad", "badlbl"}

def svg(markup: str, color: str = "#1B2230", style: str = "") -> str:
    """Inline SVG as a data-URI <img> (st.html strips <svg> elements)."""
    data = base64.b64encode(markup.replace("currentColor", color).encode()).decode()
    return f'<img alt="" aria-hidden="true" src="data:image/svg+xml;base64,{data}" style="flex:none;{style}">'


_EYE = ('<svg xmlns="http://www.w3.org/2000/svg" width="30" height="30" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2"><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/>'
        '<circle cx="12" cy="12" r="3"/></svg>')
_CHECK = ('<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" '
          'stroke="currentColor" stroke-width="2.5"><path d="M20 6L9 17l-5-5"/></svg>')
_WARN = ('<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 24 24" fill="none" '
         'stroke="currentColor" stroke-width="2"><path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 '
         '3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>')
_BIG_CHECK = ('<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 24 24" fill="none" '
              'stroke="currentColor" stroke-width="3"><path d="M20 6L9 17l-5-5"/></svg>')
_BIG_X = ('<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 24 24" fill="none" '
          'stroke="currentColor" stroke-width="3"><path d="M18 6L6 18M6 6l12 12"/></svg>')
_LOGO = svg(_EYE, "#7C83FF")
ICON_CHECK = svg(_CHECK, "#0B6B44")
ICON_WARN = svg(_WARN, "#B25E00")
ICON_OK_BIG = svg(_BIG_CHECK, "#ffffff")
ICON_BAD_BIG = svg(_BIG_X, "#ffffff")


def inject() -> None:
    st.html(f"<style>{CSS}</style>")


def html(markup: str) -> None:
    """Render a static HTML component (no scripts)."""
    st.html(markup)


def pill(text: str, kind: str = "neutral", dot: bool = False, small: bool = False, icon: str = "") -> str:
    kind = kind if kind in PILL_KINDS else "neutral"
    return (f'<span class="pill {kind}{" sm" if small else ""}">{icon}{"<span class=dot></span>" if dot else ""}'
            f'{escape(str(text))}</span>')


def header(label: str, title: str, right: str = "") -> None:
    html(f'<div class="nk-head"><div><div class="lbl">{escape(label)}</div><h1 class="nk-h1">{escape(title)}</h1>'
         f'</div><div class="nk-pills">{right}</div></div>')


def kpi(label: str, value: str, sub: str = "", color: str | None = None, unit: str = "") -> str:
    style = f";color:{color}" if color else ""
    u = f' <span style="font:500 16px Archivo,sans-serif;color:#4E5767">{escape(unit)}</span>' if unit else ""
    return (f'<div class="card"><div class="lbl">{escape(label)}</div>'
            f'<div class="big" style="margin-top:12px{style}">{escape(value)}{u}</div>'
            f'<div class="sec" style="margin-top:6px">{escape(sub)}</div></div>')


MODEL_NAMES = {"patchcore": "PatchCore", "efficient_ad": "EfficientAD", "efficientad": "EfficientAD"}


def model_name(m: str) -> str:
    return MODEL_NAMES.get(m.lower(), m)


def hhmm(ts: str | None) -> str:
    return ts[11:16] if ts else "—"


def nice(name: str | None) -> str:
    """'thread_side' -> 'Thread side'."""
    return (name or "—").replace("_", " ").capitalize()


def _section_changed() -> None:
    st.session_state["_nav_changed"] = True


def sidebar(model_line: str, llm_line: str, llm_ok: bool, status: str | None = None,
            where: str = "Offline · on-site only", section: str = "Supplier") -> None:
    """Brand, Supplier / OEM section switch, that section's page links, status footer.

    app.py sets st.session_state.nav_section to the current page's section before this runs and, when
    the switch was clicked (_nav_changed), goes to the chosen section's first page."""
    with st.sidebar:
        html(f'<div class="nk-brand">{_LOGO}<div><div class="t">NIRIKSHAK</div>'
             f'<div class="s">AI quality engineer</div></div></div>')
        st.segmented_control("Section", list(SECTIONS), key="nav_section", label_visibility="collapsed",
                             on_change=_section_changed)
        for path in SECTIONS[section]:
            title, icon = PAGES[path]
            st.page_link(path, label=title, icon=icon)
        status = status or ("Ollama ready" if llm_ok else "Ollama not running: recorded run")
        html(f'<div class="nk-foot"><div class="on"><i></i>{escape(where)}</div>'
             f'<div class="m">{escape(model_line)}<br>{escape(llm_line)}</div>'
             f'<div class="on{"" if llm_ok else " off"}" style="font-weight:500"><i></i>'
             f'{escape(status)}</div></div>')


DATA_ATTRIBUTION = (
    'Images: <a href="https://www.mvtec.com/company/research/datasets/mvtec-ad" target="_blank">MVTec AD</a> '
    "(screw), © MVTec Software GmbH, licensed "
    '<a href="https://creativecommons.org/licenses/by-nc-sa/4.0/" target="_blank">CC BY-NC-SA 4.0</a>. '
    "Bergmann et al., “MVTec AD: A Comprehensive Real-World Dataset for Unsupervised Anomaly Detection”, CVPR 2019. "
    "Scores and heatmaps are derived from it. Non-commercial prototype.")


def footer(extra: str = "") -> None:
    """Dataset attribution and licence note, at the bottom of every page."""
    html(f'<div class="sec" style="margin-top:32px;padding-top:12px;border-top:1px solid #E3E7EE;font-size:12px">'
         f'{DATA_ATTRIBUTION}{(" " + escape(extra)) if extra else ""}</div>')


def active_nav(path: str) -> None:
    """Highlight the current page in the sidebar (page_link has no stable active-state hook).

    Sidebar children: brand (1), section switch (2), then the section's page links."""
    i = SECTIONS[section_of(path)].index(path) + 2
    html(f"<style>[data-testid='stSidebarUserContent'] [data-testid='stElementContainer']:has([data-testid='stPageLink'])"
         f":nth-child({i + 1}) a{{background:#1C2340}}"
         f"[data-testid='stSidebarUserContent'] [data-testid='stElementContainer']:has([data-testid='stPageLink'])"
         f":nth-child({i + 1}) a :is(p,span){{color:#fff !important}}</style>")
