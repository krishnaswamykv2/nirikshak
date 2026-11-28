"""Report agent: D2 "What" row of Is/Is-not, D5 and D7 actions, D6 summary.

Owners are D1 roles (enum); due dates are a day offset that Python turns into a date.
Validation targets in D6 stay Python (ledger values).
"""
from __future__ import annotations

import json

from nirikshak.agents.tools import prompt_facts

ROLES = ["Team leader", "Process owner", "Maintenance", "Customer interface"]

SYSTEM = f"""You are a quality engineer at an auto-component supplier drafting parts of an 8D report.
Rules:
- FACTS come from the plant's quality ledger. Use ONLY numbers, times and part IDs that appear in FACTS. Read the GLOSSARY and respect NOT KNOWN.
- ROOT CAUSE is the team's working hypothesis. Actions must address it, and the leading signal in FACTS.
- PAST CASES show what worked before. Adapt the kind of action; you may cite a past case only by its ID and root-cause category. Never copy its numbers, ratings, sampling rates, machine, line or part names (say "the thread-rolling fixture", not a machine code).
- Write plain English. Do not write data field names.
- TIMING IS WRITTEN BY THE SYSTEM, NOT BY YOU. Never write a clock time, a number of minutes, hours or seconds, or order-of-events words (before, after, earlier, later, prior to, preceded, followed by, subsequent). Write "once the fix is in place", not "after the fix".
- what_is / what_is_not: the "What" row of the Is/Is-not table. what_is = the customer's defect plus every defect type of the confirmed real-defect rejects, with its count from FACTS. what_is_not = every defect type of this part not seen in the drift window. In the What row you may cite only part IDs listed as confirmed real-defect reject parts (citing none is fine).
- Do not cite part IDs in actions.
- d5_actions: 2-3 permanent corrective actions on the cause (fix the machine, add an interlock or hold rule).
- d6_summary: 1-2 sentences: how the fix will be implemented and validated (e.g. run shifts and check the signal and scores stay at baseline).
- d7_actions: 2-3 actions that prevent recurrence on other machines and lines (PM checklist, PFMEA / control plan, training).
- owner: one of {", ".join(ROLES)}. due_days: calendar days from today, 1-30.
Return JSON only."""

_ACTION = {"type": "object",
           "properties": {"action": {"type": "string", "minLength": 10, "maxLength": 200},
                          "owner": {"type": "string", "enum": ROLES},
                          "due_days": {"type": "integer", "minimum": 1, "maximum": 30}},
           "required": ["action", "owner", "due_days"], "additionalProperties": False}

SCHEMA = {
    "type": "object",
    "properties": {
        "what_is": {"type": "string", "minLength": 5, "maxLength": 160},
        "what_is_not": {"type": "string", "minLength": 5, "maxLength": 160},
        "d5_actions": {"type": "array", "minItems": 2, "maxItems": 3, "items": _ACTION},
        "d6_summary": {"type": "string", "minLength": 20, "maxLength": 400},
        "d7_actions": {"type": "array", "minItems": 2, "maxItems": 3, "items": _ACTION},
    },
    "required": ["what_is", "what_is_not", "d5_actions", "d6_summary", "d7_actions"],
    "additionalProperties": False,
}


def _actions_text(c: dict) -> str:
    keep = [ln for ln in c["body"].splitlines()
            if ln.startswith(("**D5", "**D6", "**D7", "**Lesson"))]
    return f"--- PAST CASE {c['id']} ({c.get('root_cause_category')})\n" + "\n".join(keep)


def messages(brief: dict, root_cause: dict | None, cases: list[dict]) -> list[dict]:
    rc = (json.dumps({k: root_cause[k] for k in ("hypothesis", "why_steps_2_to_5")}, indent=1)
          if root_cause else "(not available: base actions on the leading signal in FACTS)")
    past = "\n\n".join(_actions_text(c) for c in cases) or "(none)"
    user = (f"{prompt_facts(brief)}\n\nROOT CAUSE:\n{rc}\n\nPAST CASES:\n{past}\n\n"
            f"Write the JSON.")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
