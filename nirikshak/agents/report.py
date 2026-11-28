"""Report agent: D2 "What" row of Is/Is-not, D5 and D7 actions, D6 summary.

Owners are D1 roles (enum); due dates are a day offset that Python turns into a date.
Validation targets in D6 stay Python (ledger values).
"""
from __future__ import annotations

import json

ROLES = ["Team leader", "Process owner", "Maintenance", "Customer interface"]

SYSTEM = f"""You are a quality engineer at an auto-component supplier drafting parts of an 8D report.
Rules:
- FACTS come from the plant's quality ledger. Use ONLY numbers, times and part IDs that appear in FACTS.
- ROOT CAUSE is the team's working hypothesis. Actions must address it, and the leading signal in FACTS.
- PAST CASES show what worked before. Adapt their actions; never copy their numbers, machine names or lot IDs.
- what_is / what_is_not: the "What" row of the Is/Is-not table. what_is = the defect as the customer reported it; what_is_not = defect types or features that are not affected (a short phrase).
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
    rc = (json.dumps({k: root_cause[k] for k in ("hypothesis", "five_why")}, indent=1)
          if root_cause else "(not available: base actions on the leading signal in FACTS)")
    past = "\n\n".join(_actions_text(c) for c in cases) or "(none)"
    user = (f"FACTS:\n{json.dumps(brief, indent=1)}\n\nROOT CAUSE:\n{rc}\n\nPAST CASES:\n{past}\n\n"
            f"Write the JSON.")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
