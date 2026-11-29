"""Complaints & 8D (docs/design/investigate.html): complaint -> agents -> 8D draft -> human sign-off.

investigate(use_agents=True) runs the agent graph (local Gemma via Ollama; recorded run or template
if Ollama is not there). Python computes every fact; each D-section is tagged with who wrote it.
Nothing is sent to the OEM: a person signs the draft here, which writes signed_by / signed_at.
"""
from __future__ import annotations

from html import escape
from pathlib import Path

import streamlit as st

from nirikshak import data_source as ds
from nirikshak.oem import kb
from nirikshak.ui import state, theme
from nirikshak.ui.theme import hhmm, pill

ss = st.session_state
ss.setdefault("report_id", None)
ss.setdefault("inv_note", None)
ss.setdefault("inv_msg", None)
ss.setdefault("timings", {})      # report_id -> agent step timings (s) of runs made here
ss.setdefault("complaint_text", "Lot 47: 3 screws with damaged threads")

STEPS = [  # (title, timing keys from agents.timings_s)
    ("Trace", ("facts", "trace")),
    ("Root cause", ("retrieve", "root_cause", "replay")),
    ("Containment", ("fill_merge",)),
    ("Report", ("report", "render_store")),
]


def run_investigation():
    text = ss.complaint_text.strip()
    with st.status("Investigating the complaint…", expanded=True) as s:
        st.write("1 · Trace: parse the complaint, find the lot and its drift window in the ledger")
        who = "recorded Gemma run or template, no LLM call" if state.demo_replay() else "Gemma"
        st.write(f"2 · Root cause: leading sensor, similar past 8Ds, hypothesis ({who})")
        st.write("3 · Containment: suspect PASS parts and station rejects (Python)")
        st.write(f"4 · Report: D1–D8 narrative ({who}), guards, PDF")
        inv = ds.investigate(text, use_agents=True)
        if inv.report is None:
            s.update(label="No 8D: " + inv.note, state="error")
        else:
            total = inv.report.get("agents", {}).get("timings_s", {}).get("total")
            s.update(label=f"8D draft ready{f' in {total:.1f} s' if total else ''}", state="complete",
                     expanded=False)
    ss.inv_note = inv.note
    if inv.report is None:
        ss.inv_msg = inv.note
    else:
        ss.inv_msg, ss.report_id = None, inv.report_id
        # The graph adds timings_s after storing the draft, so keep them from the returned report.
        ss.timings[inv.report_id] = inv.report.get("agents", {}).get("timings_s", {})


def provenance(written_by: str | None, model: str | None) -> tuple[str, str]:
    """(tag text, pill kind) for a section's written_by."""
    if not written_by or written_by.startswith("template"):
        return "template", "neutral"
    if "recorded" in written_by:
        return "Gemma · recorded run", "info"
    if model and written_by.startswith(model) or "gemma" in written_by.lower():
        return "Gemma", "info"
    return "template", "neutral"


# --- load the draft to show: this session's run, else the newest in the ledger -----
R = ds.get_report(ss.report_id) if ss.report_id else ds.latest_report()
rep = R["report"] if R else None
cmp_id = rep["complaint"]["complaint_id"] if rep else "new"
status = (pill(f"Signed by {R['signed_by']}", "ok", icon=theme.ICON_CHECK) if R and R["signed_by"]
          else pill("Draft · awaiting human sign-off", "warn") if R else pill("No complaint yet", "neutral"))
theme.header(f"Complaint {cmp_id} · received from OEM" if rep else "OEM complaint", "Complaint → 8D", status)

# --- complaint input ---------------------------------------------------------------
if state.demo_replay():
    st.info("**Hosted demo, replay mode (NIRIKSHAK_DEMO_REPLAY=1): no Gemma / LLM call is made.** Investigate uses "
            "the recorded Gemma run only for sections that pass today's guards against this ledger, otherwise the "
            "sample 8D template text. Every fact (lot, drift window, times, part IDs, counts, chart, heatmaps) is "
            "computed from the ledger by Python. The note under the draft says which narrative was used. "
            "On the laptop, the same button runs Gemma locally via Ollama.", icon=":material/info:")
with st.container(key="card-complaint-in"):
    c = st.columns([5, 1], vertical_alignment="bottom")
    c[0].text_input("Complaint text", key="complaint_text")
    c[1].button("Investigate", type="primary", width="stretch", disabled=not ss.complaint_text.strip(),
                key="investigate")
if ss.get("investigate"):
    run_investigation()
    R = ds.get_report(ss.report_id) if ss.report_id else None
    rep = R["report"] if R else None
if ss.inv_msg:
    st.warning(ss.inv_msg)
if rep is None:
    state.footer()
    st.stop()

ag = rep.get("agents") or {}
model = ag.get("model")
tim = ss.timings.get(R["report_id"]) or ag.get("timings_s") or {}
ev = rep["evidence"]
w = ev["drift_window"]
cont = ev["containment_list"]
n_sus = sum(x["verdict"] == "PASS" for x in cont)
n_rej = len(cont) - n_sus


# --- agent run: 4 steps with real timings ---------------------------------------------
def step_time(keys):
    vals = [tim[k] for k in keys if k in tim]
    return sum(vals) if vals else None


rc_wb = (ag.get("written_by") or {}).get("D4")
rp_wb = (ag.get("written_by") or {}).get("D2_D5_D6_D7")
retrieved = ag.get("retrieved") or []
step_body = [
    (f"Lot {ev['lot_id']} found",
     f"Drift window {hhmm(w['start'])} – {hhmm(w['end'])}, {len(cont)} parts"),
    (f"{w['leading_signal']} led the drift",
     (f"Similar case {', '.join(retrieved)} · " if retrieved else "No similar past 8D · ")
     + f"hypothesis: {provenance(rc_wb, model)[0]}"),
    (f"{n_sus} parts to quarantine", f"{n_rej} station rejects in the red bin"),
    ("D1–D8 drafted", f"Narrative: {provenance(rp_wb, model)[0]}"
     + (f" · PDF {tim['render_store']:.1f} s" if "render_store" in tim else "")),
]
cards = []
for i, ((title, keys), (head, sub)) in enumerate(zip(STEPS, step_body), 1):
    t = step_time(keys)
    if title == "Containment":
        right = "Python" + (f" · {t:.1f} s" if t is not None else "")
    else:
        right = f"{t:.1f} s" if t is not None else "—"
    cards.append(f'<div style="padding:16px;border-radius:10px;background:#F4F5FF;border:1px solid #D9DCFF">'
                 f'<div style="display:flex;justify-content:space-between;font:600 12px \'IBM Plex Sans\',sans-serif;'
                 f'color:#3B3FD8"><span>{i} · {title.upper()}</span><span>{right}</span></div>'
                 f'<div style="font:600 15px \'IBM Plex Sans\',sans-serif;margin-top:10px">{escape(head)}</div>'
                 f'<div class="sec" style="margin-top:4px">{escape(sub)}</div></div>')
mode = ag.get("mode", "template")
mode_txt = {"live": f"{model}, offline on this machine", "replay": f"{model}, recorded run (Ollama not used)",
            "template": "template narrative (no LLM text)"}.get(mode, mode)
total = tim.get("total")
theme.html(f'<div class="card"><div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;'
           f'gap:12px;margin-bottom:16px"><div class="lbl">Agent run · {escape(mode_txt)}</div>'
           f'<div style="font:600 14px \'IBM Plex Sans\',sans-serif;color:#0B6B44">'
           f'{f"Complaint to PDF in {total:.1f} s" if total else "Timings not recorded for this draft"}</div></div>'
           f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px">'
           f'{"".join(cards)}</div></div>')

# --- report preview + evidence + sign-off -----------------------------------------------
left, right = st.columns([2, 1], gap="medium")


def section(title: str, tags: list[tuple[str, str]], body: str) -> str:
    t = "".join(pill(f"{k}: {v}" if k else v, "info" if v.startswith("Gemma") else "neutral", small=True)
                for k, v in tags)
    return (f'<div style="border-left:3px solid #1C2340;padding-left:16px"><div style="display:flex;flex-wrap:wrap;'
            f'gap:8px;align-items:center"><span style="font:700 14px \'IBM Plex Sans\',sans-serif">{title}</span>{t}'
            f'</div>{body}</div>')


P_ = 'style="margin:8px 0 0;font:14px/1.6 Archivo,sans-serif;color:#3A4254"'


def actions(xs):
    return "".join(f'<li>{escape(a["action"])} · {escape(a.get("owner", ""))}'
                   f'{" · due " + escape(a["due"]) if a.get("due") else ""}</li>' for a in xs)


with left, st.container(key="card-8d"):
    h = st.columns([3, 1.3], vertical_alignment="center")
    h[0].html(f'<div class="lbl">8D report preview · {escape(rep["report_id"])}</div>')
    pdf = Path(R["pdf_path"]) if R["pdf_path"] else None
    if pdf and pdf.exists():
        h[1].download_button("Download PDF", pdf.read_bytes(), file_name=f"{rep['report_id']}.pdf",
                             mime="application/pdf", width="stretch")
    else:
        h[1].caption("PDF not on this machine")
    d1 = rep["D1_team"]["members"]
    d2, d3, d4 = rep["D2_problem"], rep["D3_containment"], rep["D4_root_cause"]
    d5, d6, d7, d8 = (rep["D5_corrective_action"], rep["D6_implementation_validation"],
                      rep["D7_prevent_recurrence"], rep["D8_closure"])
    wb4 = provenance(d4.get("written_by"), model)[0]
    statement = d4["statement"]
    hyp = ""
    if "Hypothesis to be confirmed by the team:" in statement:
        statement, hyp = statement.split("Hypothesis to be confirmed by the team:", 1)
    what = d2["is_is_not"][0]
    team = ", ".join(f"{m['name']} ({m['role']})" for m in d1)
    # Known failure pattern: matched now, in Python, on the KB (leading signal + confirmed defect types).
    state.ensure_suppliers()
    lot_sum = ds.alert_summary(ev["lot_id"]) or {}
    pat = kb.match(w["leading_signal"], lot_sum.get("defect_types") or {}, state.kb_entries(state.kb_key()))
    fam = kb.family_of(lot_sum.get("defect_types") or {})
    if pat:
        used = (" Passed to the root-cause agent as context." if (ag.get("known_pattern") or {}).get("id") == pat["id"]
                and mode == "live" else "")
        pattern_html = (f'<p style="margin:8px 0 0;padding:12px 14px;border-radius:8px;background:#FFF6E5;'
                        f'border:1px solid #F6D79B;font:14px/1.6 \'IBM Plex Sans\',sans-serif;color:#1B2230">'
                        f'<b>Matched known pattern:</b> {escape(pat["label"])} ({escape(kb.seen_text(pat))}). '
                        f'Most common root cause: {escape(pat["root_cause_category"])}; most common fix: '
                        f'{escape(pat["corrective_action"])}.{used}</p>')
    else:
        pattern_html = (f'<p {P_}><b>Known pattern:</b> none in the knowledge base for '
                        f'{escape(kb.pattern_label(w["leading_signal"], fam))}.</p>')
    html = [
        section("D1 · Team", [("", "template")],
                f'<p {P_}>{escape(team)}</p>'),
        section("D2 · Problem", [("facts", "ledger"), ("What row", provenance(d2.get("written_by"), model)[0])],
                f'<p {P_}>{escape(d2["summary"])}</p><p {P_}><b>What is:</b> {escape(what["is"])}<br>'
                f'<b>What is not:</b> {escape(what["is_not"])}</p>'),
        section("D3 · Interim containment", [("", "ledger")],
                f'<p {P_}>{escape(d3["summary"])}</p><ul {P_}>{actions(d3["actions"])}</ul>'),
        section("D4 · Root cause", [("timing", "ledger"), ("hypothesis", wb4), ("pattern", "KB · Python")],
                f'<p {P_}>{escape(statement.strip())}</p>'
                + (f'<p style="margin:8px 0 0;padding:12px 14px;border-radius:8px;background:#F4F5FF;'
                   f'font:14px/1.6 \'IBM Plex Sans\',sans-serif;color:#1B2230"><b>Hypothesis to confirm:</b> '
                   f'{escape(hyp.strip())}</p>' if hyp else "")
                + pattern_html
                + f'<ol {P_}>{"".join(f"<li>{escape(x)}</li>" for x in d4.get("five_why", []))}</ol>'
                + f'<p {P_}><b>Escape point:</b> {escape(d4.get("escape_point", ""))}</p>'),
        section("D5 – D7 · Actions", [("", provenance(d5.get("written_by"), model)[0]),
                                     ("D6 targets", "ledger")],
                f'<ul {P_}>{actions(d5["actions"])}{actions(d7["actions"])}</ul>'
                f'<p {P_}>{escape(d6.get("summary", ""))}</p>'),
        section("D8 · Closure", [("", "template")], f'<p {P_}>{escape(d8.get("summary", ""))}</p>'),
    ]
    st.html('<div style="display:flex;flex-direction:column;gap:18px;margin-top:6px">' + "".join(html) + "</div>")

with right:
    chart = Path(ev["drift_chart_path"])
    tiles = "".join(f'<img src="{u}" alt="" style="width:100%;height:64px;object-fit:cover;border-radius:6px">'
                    for u in (state.thumb(h, 200) for h in ev.get("heatmap_paths", [])[:3]) if u)
    with st.container(key="card-evidence"):
        st.html('<div class="lbl">Evidence</div>')
        if chart.exists():
            st.image(str(chart), width="stretch")
        else:
            st.caption("Drift chart not on this machine")
        st.html(f'<div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px">{tiles}</div>'
                f'<div class="sec" style="font-size:12px;margin-top:8px">Heatmaps of station rejects in the window '
                f'(confirmed real defects first) · ledger {ev["ledger"]["rows_checked"]} rows, chain '
                f'{"intact" if ev["ledger"]["chain_ok"] else "BROKEN"} at draft time</div>')

    with st.container(key="card-signoff"):
        drafts = "The template (no LLM in this demo) drafts" if state.demo_replay() else "Gemma drafts"
        st.html(f'<div class="lbl">Engineer sign-off</div><p class="sec" style="margin:8px 0 0">{drafts}, Python '
                'guarantees every number, a person approves. Nothing goes to the OEM automatically.</p>')
        if R["signed_by"]:
            st.html(f'<div style="display:flex;align-items:center;gap:8px;font:600 13px \'IBM Plex Sans\',sans-serif;'
                    f'color:#0B6B44">{theme.ICON_CHECK}Signed by {escape(R["signed_by"])} at '
                    f'{escape(R["signed_at"][:16].replace("T", " "))} UTC</div>')
        else:
            with st.form("signoff", border=False):
                name = st.text_input("Name", placeholder="Quality engineer")
                with st.container(key="sign"):
                    submitted = st.form_submit_button("Approve and sign 8D", width="stretch")
            if submitted:
                try:
                    v = ds.sign_report(int(R["report_id"]), name)
                except ValueError as e:
                    st.error(str(e))
                else:
                    ss.signed_msg = f"Ledger verified before sign-off · {v.rows_checked} rows"
                    st.rerun()
        if ss.get("signed_msg") and R["signed_by"]:
            st.html(f'<div style="display:flex;align-items:center;gap:8px;font:600 12px \'IBM Plex Sans\',sans-serif;'
                    f'color:#0B6B44">{theme.ICON_CHECK}{escape(ss.signed_msg)}</div>')

if ss.inv_note:
    st.caption(ss.inv_note)
st.caption("Draft only. A person must review and sign before anything goes to the customer.")
