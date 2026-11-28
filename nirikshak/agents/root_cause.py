"""Root-cause agent: facts brief + retrieved past 8Ds -> D4 hypothesis, 5-Why, escape point.

The LLM never computes anything: the drift window, leading signal, lead time and correlation
are in the brief (from the ledger); the LLM only explains them as a hypothesis.
"""
from __future__ import annotations

import json

SYSTEM = """You are a quality engineer at an auto-component supplier drafting section D4 (root cause) of an 8D report.
Rules:
- FACTS come from the plant's quality ledger. Use ONLY numbers, times and part IDs that appear in FACTS.
- PAST CASES are earlier 8Ds from other parts. Use them for the type of cause and the reasoning, but never copy their numbers, machine names or lot IDs.
- The cause is not proven. Write the hypothesis as something for the team to confirm, e.g. "likely ... ; to be confirmed by ...".
- hypothesis: 2-3 sentences. Name the likely physical cause, cite the leading signal with its onset time, the lead time in minutes and the correlation r from FACTS, and say that the quiet sensors did not change.
- five_why: exactly 5 short steps, each "Why ...? Because ...", from the defect down to a system cause (a missing check or rule).
- escape_point: 1-2 sentences on why the defective parts reached the customer, using alert_time, first_confirmed_reject_time and alert_to_first_reject_min from FACTS.
- similar_case_id: the id of the past case that matches best, or "none".
Return JSON only."""


def schema(case_ids: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "hypothesis": {"type": "string", "minLength": 40, "maxLength": 700},
            "five_why": {"type": "array", "minItems": 5, "maxItems": 5,
                         "items": {"type": "string", "minLength": 10, "maxLength": 300}},
            "escape_point": {"type": "string", "minLength": 20, "maxLength": 500},
            "similar_case_id": {"type": "string", "enum": [*case_ids, "none"]},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        },
        "required": ["hypothesis", "five_why", "escape_point", "similar_case_id", "confidence"],
        "additionalProperties": False,
    }


def _case_text(c: dict) -> str:
    return (f"--- PAST CASE {c['id']} (defect: {c.get('defect')}; leading signal: {c.get('leading_signal')}; "
            f"root cause category: {c.get('root_cause_category')})\n{c['body']}")


def messages(brief: dict, cases: list[dict]) -> list[dict]:
    past = "\n\n".join(_case_text(c) for c in cases) or "(no past case with this leading signal)"
    user = f"FACTS:\n{json.dumps(brief, indent=1)}\n\nPAST CASES:\n{past}\n\nWrite the D4 JSON."
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
