"""Investigation graph: complaint -> facts -> trace -> retrieve -> root cause -> report -> 8D PDF.

    python -m nirikshak.agents.graph "Lot 47: 3 screws with damaged threads" [--save-replay]

Python owns every fact (data_source._facts / _fill_report). The LLM (local Gemma via Ollama)
writes only: the D2 What row, the D4 hypothesis + 5-Why + escape point, D5/D7 actions and the
D6 summary. Each LLM answer must pass guards.check (schema, numbers, IDs); a failed answer is
retried once with the error, then that section falls back to the template.

Narrative source, in order:
  live     - Ollama answers and NIRIKSHAK_DEMO_REPLAY is not 1;
  replay   - the recorded Gemma run in report/samples/lot47_8d_agents.json, re-checked by the
             same guards against the fresh ledger facts (for the hosted demo, no Ollama);
  template - the sample 8D text (as before agents).
The draft is never sent anywhere; a person signs it off.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from nirikshak import data_source as ds
from nirikshak.agents import guards, report, root_cause, tools, trace
from nirikshak.agents.llm import LLMError, OllamaClient
from nirikshak.oem import kb

REPLAY_PATH = ds.SAMPLE_8D.parent / "lot47_8d_agents.json"
FALLBACK = "template (LLM fallback)"
REPLAY_NOTE = "replayed from a recorded Gemma run"


@dataclass
class RunResult:
    investigation: ds.Investigation
    timings: dict[str, float] = field(default_factory=dict)      # seconds per step + "total"
    mode: str = "template"                                       # live | replay | template
    retrieved: list[dict] = field(default_factory=list)
    log: list[dict] = field(default_factory=list)                # per LLM step: attempts, result
    brief: dict | None = None


class _Timer:
    def __init__(self):
        self.t: dict[str, float] = {}
        self.t0 = time.perf_counter()

    @contextmanager
    def __call__(self, name):
        s = time.perf_counter()
        try:
            yield
        finally:
            self.t[name] = self.t.get(name, 0.0) + time.perf_counter() - s

    def done(self) -> dict[str, float]:
        return {**self.t, "total": time.perf_counter() - self.t0}


# --- recorded run (demo replay) ----------------------------------------------------

def load_replay(lot: str, path: Path | None = None) -> dict | None:
    """The recorded agent narrative for `lot`, or None."""
    path = Path(path or REPLAY_PATH)
    if not path.exists():
        return None
    ag = json.loads(path.read_text(encoding="utf-8")).get("agents") or {}
    if ag.get("lot") != lot or not ag.get("narrative"):
        return None
    return ag


def save_replay(rep: dict, path: Path | None = None) -> Path:
    """Save an agent-written 8D JSON as the recorded run, with repo-relative file paths."""
    path = Path(path or REPLAY_PATH)
    root = str(ds.ROOT) + os.sep

    def rel(o):
        if isinstance(o, str) and o.startswith(root):
            return o[len(root):].replace(os.sep, "/")
        if isinstance(o, dict):
            return {k: rel(v) for k, v in o.items()}
        if isinstance(o, list):
            return [rel(v) for v in o]
        return o
    path.write_text(json.dumps(rel(rep), indent=2), encoding="utf-8")
    return path


# --- merge ---------------------------------------------------------------------------

def _due(start: date, days: int) -> str:
    return (start + timedelta(days=int(days))).isoformat()


def merge(rep: dict, rc: dict | None, rp: dict | None, cases: list[dict], wb_rc: str, wb_rp: str,
          start: date, brief: dict | None = None) -> dict:
    """Put agent text into the ledger-filled 8D dict. D4 statement already holds the hypothesis."""
    rep = copy.deepcopy(rep)
    if rp:
        rep["D2_problem"]["is_is_not"][0] = {"q": "What", "is": rp["what_is"], "is_not": rp["what_is_not"]}
        acts = lambda xs: [{"action": a["action"], "owner": a["owner"], "due": _due(start, a["due_days"])}
                           for a in xs]
        rep["D5_corrective_action"]["actions"] = acts(rp["d5_actions"])
        rep["D6_implementation_validation"]["summary"] = rp["d6_summary"]
        rep["D7_prevent_recurrence"]["actions"] = acts(rp["d7_actions"])
    if rc:
        d4 = rep["D4_root_cause"]
        case = next((c for c in cases if c["id"] == rc["similar_case_id"]), None)
        if case:
            d4["statement"] += (f" Similar past case: {case['id']} ({case.get('root_cause_category')}). "
                                f"Agent confidence: {rc['confidence']}.")
            if case.get("root_cause_category"):
                d4["root_cause_category"] = case["root_cause_category"]
            d4["evidence"] = [*d4["evidence"], case["id"]]
        d4["five_why"] = [tools.why_step1(brief), *rc["why_steps_2_to_5"]] if brief else rc["why_steps_2_to_5"]
        # Times, gaps and the order of events are Python's; the LLM only says why it escaped.
        d4["escape_point"] = f"{tools.timing_sentence(brief)} {rc['escape_reason']}" if brief else rc["escape_reason"]
    rep["D2_problem"]["written_by"] = f"{wb_rp} (What row); summary and other rows from ledger facts"
    rep["D4_root_cause"]["written_by"] = (f"{wb_rc} (hypothesis, 5-Why steps 2-5, escape reason); evidence, "
                                          f"5-Why step 1 and event timing from ledger")
    for k in ("D5_corrective_action", "D6_implementation_validation", "D7_prevent_recurrence"):
        rep[k]["written_by"] = wb_rp + (" (summary); validation targets from ledger"
                                        if k.startswith("D6") else "")
    return rep


# --- the graph -----------------------------------------------------------------------

def run_investigation(text: str, llm=None, replay_path: Path | None = None) -> RunResult:
    tm = _Timer()
    llm = llm or OllamaClient()
    out = RunResult(ds.Investigation(None, None, None, ""))
    conn = ds._conn()
    try:
        with tm("facts"):
            lot, f, msg = ds.lot_facts(conn, text)
        if f is None:                                   # no lot / no alert: no LLM call at all
            out.investigation = ds.Investigation(lot, None, None, msg)
            out.timings = tm.done()
            return out
        part_ids = {p["part_id"] for p in f["parts"]}
        lot_ids = {p["lot_id"] for p in f["parts"]}

        replay_forced = os.environ.get("NIRIKSHAK_DEMO_REPLAY") == "1"
        with tm("trace"):
            live = not replay_forced and llm.available()
            llm_error = None if live or replay_forced else f"Ollama not reachable or {llm.model} not installed"
            tr = trace.regex_parse(text)
            if live:
                try:
                    tr, att, wb = trace.run(llm, text)
                    out.log.append({"step": "trace", "attempts": att, "written_by": wb})
                except LLMError as e:
                    live, llm_error = False, str(e)

        with tm("retrieve"):
            brief = tools.facts_brief(f, tr["defect_description"], tr["quantity"])
            cases = tools.retrieve_past_8d(brief["leading_signal"], tr["defect_description"])
            case_ids = sorted(c["id"] for c in cases)
            # Known failure pattern: matched in Python on (leading signal, defect type) in the OEM KB.
            pat = kb.known_pattern(brief["leading_signal"], brief["defect_types_seen"])
            pattern = kb.pattern_brief(pat) if pat else None
        out.brief, out.retrieved = brief, cases
        # The pattern's text joins the past cases for the copy guard (its numbers / codes may not be copied).
        guard_cases = cases + ([{"id": "", "body": root_cause.pattern_text(pattern)}] if pattern else [])

        def checker(schema):
            return lambda raw: guards.check(raw, schema, brief, part_ids, lot_ids, guard_cases)

        rc_schema = root_cause.schema(case_ids)
        rc = rp = None
        wb_rc = wb_rp = FALLBACK
        for step, msgs, schema in (("root_cause", lambda: root_cause.messages(brief, cases, pattern), rc_schema),
                                   ("report", lambda: report.messages(brief, rc, cases), report.SCHEMA)):
            with tm(step):
                if not live:
                    continue
                try:
                    obj, att = guards.ask(llm, step, msgs(), schema, checker(schema))
                except LLMError as e:
                    live, llm_error = False, str(e)
                    out.log.append({"step": step, "attempts": [], "written_by": None, "llm_error": str(e)})
                    continue
                out.log.append({"step": step, "attempts": att, "written_by": llm.model if obj else FALLBACK})
                if obj is not None:
                    if step == "root_cause":
                        rc, wb_rc = obj, llm.model
                    else:
                        rp, wb_rp = obj, llm.model
        mode = "live" if (rc or rp) and not llm_error else None

        # Replay the recorded Gemma run for sections that have no live text (Ollama down / forced).
        replay_used, replay_label, replay_rejected = False, "", False
        if (replay_forced or llm_error) and rc is None and rp is None:
            with tm("replay"):
                rec = load_replay(lot, replay_path)
                if rec:
                    replay_rejected = True                      # only reported if no section replays
                    replay_label = f"{rec['model']}, recorded {rec.get('recorded_at', '?')[:10]}"
                    wb = f"{rec['model']} ({REPLAY_NOTE}, {rec.get('recorded_at', '?')[:10]})"
                    for step, schema in (("root_cause", rc_schema), ("report", report.SCHEMA)):
                        raw = json.dumps(rec["narrative"].get(step))
                        try:
                            obj = checker(schema)(raw)
                            err = None
                        except guards.GuardError as e:
                            obj, err = None, str(e)
                        out.log.append({"step": f"{step} (replay)", "attempts": [{"raw": raw, "error": err}],
                                        "written_by": wb if obj else FALLBACK})
                        if obj is not None:
                            replay_used = True
                            if step == "root_cause":
                                rc, wb_rc = obj, wb
                            else:
                                rp, wb_rp = obj, wb
        if mode is None:
            mode = "replay" if replay_used else ("live" if rc or rp else "template")
        out.mode = mode

        with tm("fill_merge"):
            complaint = ds.record_complaint(conn, text, lot)
            hyp = rc["hypothesis"] if rc else None            # None: template for the leading signal
            rep = ds.template_report(f, complaint, hypothesis=hyp)
            start = datetime.fromisoformat(complaint["ts"]).date()
            rep = merge(rep, rc, rp, cases, wb_rc, wb_rp, start, brief)
            models = sorted({w.split(" ")[0] for w in (wb_rc, wb_rp) if w != FALLBACK})
            rep["generated_by"] = (f"Nirikshak agents (facts: ledger, Python; narrative: "
                                   f"{', '.join(models) or 'sample 8D template'}{'; ' + REPLAY_NOTE if replay_used else ''})")
            rep["agents"] = {
                "lot": lot, "mode": mode, "model": llm.model, "recorded_at": complaint["ts"],
                "retrieved": [c["id"] for c in cases], "trace": tr,
                "written_by": {"D4": wb_rc, "D2_D5_D6_D7": wb_rp},
                "narrative": {"root_cause": rc, "report": rp} if mode == "live" else None,
                "llm_error": llm_error,
                "known_pattern": pattern,
            }
        with tm("render_store"):
            pdf, report_id = ds.render_and_store(conn, rep, complaint)
    finally:
        conn.close()

    out.timings = tm.done()
    rep["agents"]["timings_s"] = {k: round(v, 2) for k, v in out.timings.items()}
    fell = [s for s, w in (("D4", wb_rc), ("D2/D5-D7", wb_rp)) if w == FALLBACK]
    if mode == "live":
        note = f"Narrative written by {llm.model} on this machine (D2 What row, D4, D5-D7)."
    elif mode == "replay":
        note = (f"Ollama not used ({'NIRIKSHAK_DEMO_REPLAY=1' if replay_forced else llm_error}); narrative "
                f"{REPLAY_NOTE} ({replay_label}), merged with fresh ledger facts.")
    else:
        why = llm_error or ("NIRIKSHAK_DEMO_REPLAY=1" if replay_forced else "guards rejected the LLM output")
        if replay_rejected:
            why += f"; the recorded Gemma run ({replay_label}) failed the current guards"
        note = f"LLM narrative not available ({why}); D-section narrative is the sample 8D template."
    if fell and mode != "template":
        note += f" Template text used for {', '.join(fell)} (LLM fallback)."
    note += (f" Facts from the ledger and alert #{f['alert']['alert_id']} for {lot}. "
             f"Draft: a person must review and sign.")
    out.investigation = ds.Investigation(lot, rep, pdf, note, complaint["complaint_id"], report_id)
    return out


# --- CLI -----------------------------------------------------------------------------

def _print(res: RunResult) -> None:
    inv = res.investigation
    print(f"mode: {res.mode}\nnote: {inv.note}")
    if inv.report is None:
        return
    print("\nper-step timings (s):")
    for k, v in res.timings.items():
        print(f"  {k:<13}{v:8.2f}")
    print("\nretrieved past 8D:", ", ".join(f"{c['id']} ({c.get('root_cause_category')}, "
                                             f"leading_signal={c.get('leading_signal')}, overlap={c['overlap']})"
                                             for c in res.retrieved) or "none")
    for e in res.log:
        n = len(e["attempts"])
        status = e.get("llm_error") or ("ok" if e["written_by"] != FALLBACK else "FELL BACK to template")
        print(f"\n[{e['step']}] attempts={n} -> {status}")
        if e["written_by"] == FALLBACK or any(a["error"] for a in e["attempts"]):
            for i, a in enumerate(e["attempts"], 1):
                print(f"  attempt {i} guard error: {a['error']}")
                print(f"  attempt {i} raw output: {a['raw']}")
    rep = inv.report
    what = rep["D2_problem"]["is_is_not"][0]
    print(f"\nD2 What row ({rep['D2_problem']['written_by']}):\n  Is:     {what['is']}\n  Is not: {what['is_not']}")
    d4 = rep["D4_root_cause"]
    print(f"\nD4 written_by: {d4['written_by']}\nD4 statement:\n  {d4['statement']}\n5-Why:")
    for w in d4["five_why"]:
        print(f"  - {w}")
    print(f"Escape point:\n  {d4['escape_point']}")
    for key, code in (("D5_corrective_action", "D5"), ("D7_prevent_recurrence", "D7")):
        print(f"\n{code} ({rep[key]['written_by']}):")
        for a in rep[key]["actions"]:
            print(f"  - {a['action']}  [{a['owner']}, due {a['due']}]")
    print(f"\nPDF: {inv.pdf_path}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("complaint", nargs="?", default="Lot 47: 3 screws with damaged threads")
    ap.add_argument("--save-replay", action="store_true",
                    help=f"if the run is live with no fallback, save it as {REPLAY_PATH.name}")
    args = ap.parse_args()
    err = ds.ensure_ledger()
    if err:
        sys.exit(err)
    res = run_investigation(args.complaint)
    _print(res)
    if args.save_replay:
        ok = res.mode == "live" and FALLBACK not in res.investigation.report["agents"]["written_by"].values()
        if ok:
            print("saved recorded run:", save_replay(res.investigation.report))
        else:
            print("NOT saving recorded run: not a clean live run")


if __name__ == "__main__":
    main()
