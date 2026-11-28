"""Agents with a fake LLM (no Ollama needed): guards, retry, fallbacks, replay, wire-in."""
import json
from pathlib import Path

import pytest
from pypdf import PdfReader

from nirikshak import data_source as ds
from nirikshak.agents import graph, guards, tools, trace
from nirikshak.agents.llm import LLMError, OllamaClient
from nirikshak.ledger import connect
from nirikshak.report.render import check_pdf

COMPLAINT = "Lot 47: 3 screws with damaged threads"

GOOD_TRACE = {"lot_id": "L47", "defect_description": "damaged threads", "quantity": 3}
GOOD_RC = {
    "hypothesis": "Likely fixture clamp wear: a loose part vibrates during rolling and damages the thread. "
                  "vib_rms tracks the anomaly score with r=0.78 from its onset part L47-0008; current_a and "
                  "temp_c did not change. To be confirmed by maintenance.",
    "why_steps_2_to_5": [
                 "Why did vib_rms rise? Because the part moved in the fixture.",
                 "Why did it move? Because the clamp jaws were worn.",
                 "Why worn jaws not found? Because the PM has no wear check.",
                 "Why no check? Because vibration is not a monitored characteristic."],
    "escape_reason": "No rule tied the drift alert to holding the lot, so passed parts in the drift window "
                     "were not quarantined.",
    "similar_case_id": "8D-2025-014", "confidence": "medium",
}
GOOD_REPORT = {
    "what_is": "Damaged threads (3 reported); confirmed rejects: thread_side x6, thread_top x3, "
               "manipulated_front x2",
    "what_is_not": "scratch_head, scratch_neck",
    "d5_actions": [{"action": "Replace the fixture clamp jaws on the rolling station", "owner": "Maintenance",
                    "due_days": 3},
                   {"action": "Drift alert puts the running lot on dispatch hold", "owner": "Team leader",
                    "due_days": 7}],
    "d6_summary": "Once the jaws are changed, run 3 shifts and confirm vib_rms stays near 1.80 and PASS scores "
                  "stay below the drift limit 0.463.",
    "d7_actions": [{"action": "Add clamp jaw wear check to the weekly PM checklist", "owner": "Maintenance",
                    "due_days": 14},
                   {"action": "Update PFMEA and control plan with vibration monitoring", "owner": "Team leader",
                    "due_days": 21}],
}


class FakeLLM:
    """Returns queued answers per step (the last one repeats). Exceptions are raised."""
    model = "fake-gemma"

    def __init__(self, up=True, **answers):
        self.up = up
        self.answers = {"trace": [GOOD_TRACE], "root_cause": [GOOD_RC], "report": [GOOD_REPORT], **answers}
        self.calls = []

    def available(self):
        return self.up

    def chat(self, messages, schema, step=""):
        self.calls.append({"step": step, "messages": messages, "schema": schema})
        q = self.answers[step]
        a = q.pop(0) if len(q) > 1 else q[0]
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, str) else json.dumps(a)


# `ledger` fixture: tests/conftest.py (fresh copy of a session-seeded ledger)


def _pdf_text(path):
    return " ".join(" ".join(p.extract_text() or "" for p in PdfReader(str(path)).pages).split())


# --- happy path ------------------------------------------------------------------

def test_happy_path_llm_text_in_report_facts_from_ledger(ledger):
    llm = FakeLLM()
    res = graph.run_investigation(COMPLAINT, llm=llm)
    inv, rep = res.investigation, res.investigation.report
    assert res.mode == "live" and [c["step"] for c in llm.calls] == ["trace", "root_cause", "report"]
    assert [c["id"] for c in res.retrieved] == ["8D-2025-014"]
    d4 = rep["D4_root_cause"]
    assert GOOD_RC["hypothesis"] in d4["statement"]
    assert d4["five_why"] == [tools.why_step1(res.brief), *GOOD_RC["why_steps_2_to_5"]]
    assert d4["five_why"][0] == ("Why were threads damaged (thread_side x6, thread_top x3, manipulated_front x2)? "
                                 "Because the parts were made in the drift window, while vib_rms was above its "
                                 "baseline 1.80 and moved with the anomaly score (r=0.78); current_a and temp_c "
                                 "did not change.")
    assert d4["statement"].startswith("Ledger evidence:")                # Python facts stay first
    assert "Similar past case: 8D-2025-014" in d4["statement"]
    # escape point: Python's ledger timing first, then the LLM's reason
    assert d4["escape_point"] == (
        "Sequence from the ledger: vib_rms left its baseline at 14:38 (L47-0008); the drift alert followed at "
        "15:06 (L47-0063), 27.5 min after that onset; the first confirmed real-defect reject came at 15:26 "
        "(L47-0103), 20.0 min after the alert. " + GOOD_RC["escape_reason"])
    assert rep["D2_problem"]["is_is_not"][0]["is"] == GOOD_REPORT["what_is"]
    assert rep["D5_corrective_action"]["actions"][0]["owner"] == "Maintenance"
    assert rep["D7_prevent_recurrence"]["actions"][1]["due"] > rep["D5_corrective_action"]["actions"][0]["due"]
    for k in ("D2_problem", "D4_root_cause", "D5_corrective_action", "D6_implementation_validation",
              "D7_prevent_recurrence"):
        assert rep[k]["written_by"].startswith("fake-gemma"), k
    # facts are the ledger's, same as the template path
    alert = dict(connect(ledger).execute("SELECT * FROM alerts WHERE lot_id='L47'").fetchone())
    assert rep["evidence"]["drift_window"]["start"] == alert["window_start"]
    assert rep["status"].startswith("DRAFT")
    assert set(res.timings) >= {"facts", "trace", "retrieve", "root_cause", "report", "render_store", "total"}
    # PDF shows the provenance
    assert all(check_pdf(inv.pdf_path)["sections"].values())
    assert "Narrative written by: fake-gemma" in _pdf_text(inv.pdf_path)
    # prompt carries the facts brief and the retrieved case
    user = llm.calls[1]["messages"][1]["content"]
    assert 'Minutes from vibration onset to drift window start: 9.5' in user and "PAST CASE 8D-2025-014" in user


def test_schema_is_passed_to_llm(ledger):
    llm = FakeLLM()
    graph.run_investigation(COMPLAINT, llm=llm)
    rc_schema = llm.calls[1]["schema"]
    assert rc_schema["properties"]["why_steps_2_to_5"]["minItems"] == 4
    assert rc_schema["properties"]["similar_case_id"]["enum"] == ["8D-2025-014", "none"]


# --- guards, retry, fallback -----------------------------------------------------

BAD_RC = {**GOOD_RC, "hypothesis": "Clamp wear: vibration rose for 3 hours and sampling of 1 in 50 missed a "
                                   "0.7% defect rate, as in the past case."}


def test_hallucinated_number_retried_then_template(ledger):
    llm = FakeLLM(root_cause=[BAD_RC, BAD_RC])
    res = graph.run_investigation(COMPLAINT, llm=llm)
    rep = res.investigation.report
    rc_calls = [c for c in llm.calls if c["step"] == "root_cause"]
    assert len(rc_calls) == 2
    retry_msg = rc_calls[1]["messages"][-1]["content"]
    assert "numbers not in FACTS: 50, 0.7" in retry_msg                   # 3 is a small count
    assert ds.TEMPLATE_HYPOTHESIS in rep["D4_root_cause"]["statement"]
    assert rep["D4_root_cause"]["written_by"].startswith(graph.FALLBACK)
    assert rep["D5_corrective_action"]["written_by"].startswith("fake-gemma")   # other sections kept
    log = next(e for e in res.log if e["step"] == "root_cause")
    assert [a["raw"] for a in log["attempts"]] == [json.dumps(BAD_RC)] * 2 and log["attempts"][1]["error"]
    assert "Template text used for D4" in res.investigation.note


def test_retry_with_error_then_accepted(ledger):
    llm = FakeLLM(root_cause=[BAD_RC, GOOD_RC])
    res = graph.run_investigation(COMPLAINT, llm=llm)
    assert GOOD_RC["hypothesis"] in res.investigation.report["D4_root_cause"]["statement"]
    assert res.investigation.report["D4_root_cause"]["written_by"].startswith("fake-gemma")


def test_unknown_part_id_rejected(ledger):
    bad = {**GOOD_RC, "escape_reason": "Part L47-9999 escaped because no hold rule existed."}
    res = graph.run_investigation(COMPLAINT, llm=FakeLLM(root_cause=[bad]))
    log = next(e for e in res.log if e["step"] == "root_cause")
    assert "part IDs not in the ledger: L47-9999" in log["attempts"][0]["error"]
    assert res.investigation.report["D4_root_cause"]["written_by"].startswith(graph.FALLBACK)


def test_bad_json_and_schema_are_rejected(ledger):
    short = {**GOOD_RC, "why_steps_2_to_5": GOOD_RC["why_steps_2_to_5"][:3]}
    res = graph.run_investigation(COMPLAINT, llm=FakeLLM(root_cause=["{not json", short]))
    errs = [a["error"] for a in next(e for e in res.log if e["step"] == "root_cause")["attempts"]]
    assert "not valid JSON" in errs[0] and "why_steps_2_to_5" in errs[1]


def test_ollama_error_falls_back_to_template(ledger):
    llm = FakeLLM(root_cause=[LLMError("timed out")])
    res = graph.run_investigation(COMPLAINT, llm=llm)
    inv = res.investigation
    assert res.mode == "template" and inv.report is not None and inv.pdf_path.exists()
    assert "report" not in [c["step"] for c in llm.calls]                 # stop calling a dead LLM
    assert "timed out" in inv.note and "sample 8D template" in inv.note
    assert inv.report["D4_root_cause"]["written_by"].startswith(graph.FALLBACK)


def test_ollama_down_no_llm_calls(ledger):
    llm = FakeLLM(up=False)
    res = graph.run_investigation(COMPLAINT, llm=llm)
    assert llm.calls == [] and res.mode == "template"
    assert "not reachable" in res.investigation.note


def test_lot_without_alert_makes_no_llm_call(ledger):
    llm = FakeLLM()
    res = graph.run_investigation("Lot 45: 2 screws with damaged threads", llm=llm)
    assert res.investigation.report is None and "No drift alert for lot L45" in res.investigation.note
    assert llm.calls == []


# --- demo replay -----------------------------------------------------------------

def _record(tmp_path):
    rep = graph.run_investigation(COMPLAINT, llm=FakeLLM()).investigation.report
    return graph.save_replay(rep, tmp_path / "recorded.json")


def test_replay_when_ollama_unreachable(ledger, tmp_path):
    path = _record(tmp_path)
    saved = json.loads(path.read_text())
    assert not str(saved["evidence"]["drift_chart_path"]).startswith(str(ds.ROOT))   # repo-relative
    llm = FakeLLM(up=False)
    res = graph.run_investigation(COMPLAINT, llm=llm, replay_path=path)
    rep = res.investigation.report
    assert llm.calls == [] and res.mode == "replay"
    assert "replayed from a recorded Gemma run" in res.investigation.note
    assert GOOD_RC["hypothesis"] in rep["D4_root_cause"]["statement"]
    assert graph.REPLAY_NOTE in rep["D4_root_cause"]["written_by"]
    assert rep["evidence"]["ledger"]["chain_ok"]                          # fresh facts


def test_replay_forced_by_env(ledger, tmp_path, monkeypatch):
    path = _record(tmp_path)
    monkeypatch.setenv("NIRIKSHAK_DEMO_REPLAY", "1")
    llm = FakeLLM()
    res = graph.run_investigation(COMPLAINT, llm=llm, replay_path=path)
    assert llm.calls == [] and res.mode == "replay" and "NIRIKSHAK_DEMO_REPLAY=1" in res.investigation.note


def test_replay_is_guarded_against_fresh_facts(ledger, tmp_path):
    path = _record(tmp_path)
    saved = json.loads(path.read_text())
    saved["agents"]["narrative"]["root_cause"]["hypothesis"] += " Lead time was 42 min."
    path.write_text(json.dumps(saved))
    res = graph.run_investigation(COMPLAINT, llm=FakeLLM(up=False), replay_path=path)
    rep = res.investigation.report
    assert rep["D4_root_cause"]["written_by"].startswith(graph.FALLBACK)
    assert graph.REPLAY_NOTE in rep["D5_corrective_action"]["written_by"]


# --- wire-in ---------------------------------------------------------------------

def test_investigate_use_agents(ledger):
    inv = ds.investigate(COMPLAINT, use_agents=True, llm=FakeLLM())
    assert GOOD_RC["hypothesis"] in inv.report["D4_root_cause"]["statement"]
    r = dict(connect(ledger).execute("SELECT * FROM reports_8d").fetchone())
    assert r["signed_by"] is None and json.loads(r["json"])["agents"]["mode"] == "live"


def test_investigate_falls_back_if_agents_crash(ledger, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("graph bug")
    monkeypatch.setattr(graph, "run_investigation", boom)
    inv = ds.investigate(COMPLAINT, use_agents=True)
    assert inv.report is not None and "Agents failed (RuntimeError: graph bug)" in inv.note


# --- units -----------------------------------------------------------------------

BRIEF = {"lead_time_min": 9.5, "correlation_r": 0.78, "leading_signal_baseline": 1.8, "drift_limit": 0.463,
         "parts_in_window": 99, "leading_signal_onset": "14:38", "alert_time": "15:06", "date": "30 Nov 2026",
         "lot": "L47"}


@pytest.mark.parametrize("text, ok", [
    ("onset 9.5 min before", True), ("about 10 min before", True), ("r=0.78", True), ("r of 0.8", True),
    ("baseline 1.80", True), ("limit 0.463", True), ("99 parts", True), ("5 whys over 3 shifts", True),
    ("at 14:38 and 15:06", True), ("on 30 Nov 2026", True), ("lot L47, part L47-0103, case 8D-2025-014", True),
    ("M8 bolt on TR-2, gemma3", True),
    ("1 in 50 sampled", False), ("0.7% rate", False), ("r=0.9", False), ("at 13:00", False),
    ("lead 12 min", False), ("baseline 1.21", False),
])
def test_number_guard(text, ok):
    if ok:
        guards.number_guard({"t": text}, BRIEF)
    else:
        with pytest.raises(guards.GuardError):
            guards.number_guard({"t": text}, BRIEF)


def test_id_guard():
    guards.id_guard({"t": "L47-0103 in L47, like 8D-2025-014"}, {"L47-0103"}, {"L47"}, {"8D-2025-014"})
    for text in ("L47-0999", "lot L99", "8D-2026-003"):
        with pytest.raises(guards.GuardError):
            guards.id_guard({"t": text}, {"L47-0103"}, {"L47"}, {"8D-2025-014"})


@pytest.mark.parametrize("signal, defect, expected", [
    ("vib_rms", "damaged threads", ["8D-2025-014"]),
    ("temp_c", "tight threads", ["8D-2026-003"]),
    ("current_a", "burr under head", ["8D-2025-022"]),
    ("none", "scratches", ["8D-2026-009"]),
])
def test_retrieval_filters_on_leading_signal(signal, defect, expected):
    assert [c["id"] for c in tools.retrieve_past_8d(signal, defect)] == expected


def test_trace_regex_wins_on_conflict():
    llm = FakeLLM(trace=[{"lot_id": "L74", "defect_description": "damaged threads", "quantity": 5}])
    out, _, _ = trace.run(llm, COMPLAINT)
    assert out["lot_id"] == "L47" and out["quantity"] == 3 and "L74" in out["conflict"]
    assert trace.regex_parse(COMPLAINT) == {"lot_id": "L47", "defect_description": "damaged threads",
                                            "quantity": 3}


def test_ollama_client_payload(monkeypatch):
    seen = {}

    def fake_post(self, path, body, timeout):
        seen.update(path=path, body=body)
        return {"message": {"content": "{}"}}
    monkeypatch.setattr(OllamaClient, "_post", fake_post)
    schema = {"type": "object"}
    assert OllamaClient(model="gemma3:4b").chat([{"role": "user", "content": "x"}], schema) == "{}"
    assert seen["path"] == "/api/chat" and seen["body"]["format"] == schema
    assert seen["body"]["options"]["temperature"] == 0 and seen["body"]["stream"] is False
    assert seen["body"]["model"] == "gemma3:4b"


def test_ollama_client_closed_port_raises():
    c = OllamaClient(host="http://127.0.0.1:1", timeout=2)
    assert not c.available(timeout=2)
    with pytest.raises(LLMError):
        c.chat([{"role": "user", "content": "x"}], {"type": "object"})


# --- tightened guards: past-case copying, field names, What row, brief clarity ------

def _l47_brief_and_cases(ledger):
    f = ds._facts(connect(ledger), "L47")
    return (tools.facts_brief(f, "damaged threads", 3), tools.retrieve_past_8d("vib_rms", "damaged threads"),
            f)


def test_brief_has_defect_types_and_prompt_is_plain_english(ledger):
    brief, cases, _ = _l47_brief_and_cases(ledger)
    assert brief["defect_types_seen"] == {"thread_side": 6, "thread_top": 3, "manipulated_front": 2}
    assert brief["defect_types_not_seen"] == ["scratch_head", "scratch_neck"]
    text = tools.prompt_facts(brief)
    assert "Drift alert time: 15:06" in text and "alert_time" not in text
    assert "drift alert = anomaly-score drift alert (not a vibration alert)" in text
    assert "vibration onset = when vib_rms left its baseline" in text
    assert "first confirmed reject = first station reject labelled real_defect" in text
    assert "do NOT know when the parts reached the customer" in text
    assert "r is the correlation between vib_rms and the anomaly score, not a score of vib_rms" in text
    assert "not why the alert happened" in text and "not the part" in text


def test_past_tokens_exclude_case_ids_and_method_name(ledger):
    _, cases, _ = _l47_brief_and_cases(ledger)
    nums, codes = guards.past_tokens(cases)
    assert {"TR-2", "M8", "L112"} <= codes
    assert {50.0, 0.7, 6.0} <= nums
    assert 2025.0 not in nums and 14.0 not in nums and 5.0 not in nums       # 8D-2025-014, "5-Why"


@pytest.mark.parametrize("text, ok", [
    ("Replace the clamp jaws on TR-2", False),             # machine code from the past case
    ("Same as on the M8 bolts", False),
    ("Update PFMEA (occurrence rating 6)", False),         # 6 is also a brief count: rating pattern catches it
    ("FMEA occurrence 6 -> 3", False),
    ("Sample 1 in 50 parts", False),
    ("within 4 weeks", False),                             # small count, but copied from the past case
    ("Run 3 shifts after the fix", True),                  # 3 is in the past case AND in FACTS
    ("Similar to 8D-2025-014 (machine - fixture wear)", True),
    ("Follow the 5-Why method", True),
    ("Replace the thread-rolling fixture clamp jaws within 2 days", True),
])
def test_past_case_guard(ledger, text, ok):
    brief, cases, _ = _l47_brief_and_cases(ledger)
    if ok:
        guards.past_case_guard({"t": text}, brief, cases)
    else:
        with pytest.raises(guards.GuardError, match="past case|rating"):
            guards.past_case_guard({"t": text}, brief, cases)


@pytest.mark.parametrize("text, ok", [
    ("(alert_time: 15:06, first_confirmed_reject_time: 15:26)", False),
    ("lead_time_min was 9.5", False),
    ("vib_rms rose while current_a and temp_c did not", True),
    ("thread_side and scratch_head, labelled real_defect / false_alarm", True),
])
def test_field_name_guard(ledger, text, ok):
    brief, _, _ = _l47_brief_and_cases(ledger)
    if ok:
        guards.field_name_guard({"t": text}, brief)
    else:
        with pytest.raises(guards.GuardError, match="field names"):
            guards.field_name_guard({"t": text}, brief)


@pytest.mark.parametrize("is_, is_not, err", [
    (GOOD_REPORT["what_is"], GOOD_REPORT["what_is_not"], None),
    ("Thread side x6, thread top x3, manipulated front x2", "Scratch head; scratch neck", None),
    ("damaged threads", "thread geometry", "missing thread_side"),
    (GOOD_REPORT["what_is"], "scratch_head, scratch_neck, thread_top", "names types that were seen"),
])
def test_what_row_guard(ledger, is_, is_not, err):
    brief, _, _ = _l47_brief_and_cases(ledger)
    obj = {"what_is": is_, "what_is_not": is_not}
    if err is None:
        guards.what_row_guard(obj, brief)
    else:
        with pytest.raises(guards.GuardError, match=err):
            guards.what_row_guard(obj, brief)


def test_copied_machine_code_retried_then_fallback(ledger):
    bad = {**GOOD_REPORT, "d5_actions": [{"action": "Replace clamp jaw inserts on machine TR-2",
                                          "owner": "Maintenance", "due_days": 3}] * 2}
    llm = FakeLLM(report=[bad, bad])
    res = graph.run_investigation(COMPLAINT, llm=llm)
    rep = res.investigation.report
    retry = [c for c in llm.calls if c["step"] == "report"][1]["messages"][-1]["content"]
    assert "codes copied from the past case: TR-2" in retry and "only by its ID and root-cause category" in retry
    assert rep["D5_corrective_action"]["written_by"].startswith(graph.FALLBACK)
    assert "TR-2" not in json.dumps({k: v for k, v in rep.items() if k != "agents"})
    assert rep["D4_root_cause"]["written_by"].startswith("fake-gemma")


# --- timing is Python's; part IDs per field and role ----------------------------

@pytest.mark.parametrize("text, ok", [
    ("The drift alert at 15:06 was missed", False),
    ("the reject came 20 minutes later", False),
    ("vibration rose before the drift", False),
    ("defects appeared after the alert", False),
    ("within minutes", False),
    ("ran for 2 h", False),
    ("No rule tied the drift alert to holding the lot", True),
    ("Once the fix is in place, run 3 shifts", True),
    ("Similar to 8D-2025-014; lot L47 part L47-0103", True),
])
def test_timing_guard(text, ok):
    if ok:
        guards.timing_guard({"t": text})
    else:
        with pytest.raises(guards.GuardError, match="times, durations or order"):
            guards.timing_guard({"t": text})


@pytest.mark.parametrize("obj, err", [
    ({"what_is": "thread_side on L47-0103"}, None),                                   # confirmed reject
    ({"what_is": "thread_side on L47-0063 and L47-0008"}, "not a confirmed real-defect reject"),
    ({"hypothesis": "vib_rms rose from the onset part L47-0008"}, None),
    ({"escape_reason": "The drift alert part L47-0063 was not acted on."}, None),
    ({"why_steps_2_to_5": ["Why? Because the first confirmed reject L47-0103 had thread damage."]}, None),
    ({"hypothesis": "The drift alert came at L47-0008."}, "is the vibration onset part but is cited as the drift"),
    ({"escape_reason": "Part L47-0063 escaped."}, "without its role"),
    ({"hypothesis": "Reject L47-0050 shows damage."}, "is not the onset, drift alert or first confirmed reject"),
    ({"d5_actions": [{"action": "Re-inspect L47-0103"}]}, "do not cite part IDs"),
])
def test_part_role_guard(ledger, obj, err):
    brief, _, _ = _l47_brief_and_cases(ledger)
    assert (brief["onset_part"], brief["alert_part"], brief["first_confirmed_reject_part"]) == (
        "L47-0008", "L47-0063", "L47-0103")
    if err is None:
        guards.part_role_guard(obj, brief)
    else:
        with pytest.raises(guards.GuardError, match=err):
            guards.part_role_guard(obj, brief)


def test_llm_timing_claim_retried_then_template(ledger):
    bad = {**GOOD_RC, "escape_reason": "The drift alert came 20 minutes after the first reject."}
    llm = FakeLLM(root_cause=[bad, bad])
    res = graph.run_investigation(COMPLAINT, llm=llm)
    retry = [c for c in llm.calls if c["step"] == "root_cause"][1]["messages"][-1]["content"]
    assert "times, durations or order-of-events words: minutes, after" in retry
    d4 = res.investigation.report["D4_root_cause"]
    assert d4["written_by"].startswith(graph.FALLBACK) and "20 minutes after the first" not in d4["escape_point"]
