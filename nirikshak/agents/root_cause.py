"""Root-cause agent: facts brief + retrieved past 8Ds -> D4 hypothesis, 5-Why, escape point.

The LLM never computes anything: the drift window, leading signal, lead time and correlation
are in the brief (from the ledger); the LLM only explains them as a hypothesis.
"""
from __future__ import annotations

from nirikshak.agents.tools import prompt_facts, why_step1

SYSTEM = """You are a quality engineer at an auto-component supplier drafting section D4 (root cause) of an 8D report.
Rules:
- FACTS come from the plant's quality ledger. Use ONLY numbers, times and part IDs that appear in FACTS. Read the GLOSSARY and respect NOT KNOWN.
- PAST CASES are earlier 8Ds on other parts and machines. Use them only for the type of cause and the reasoning. You may cite a past case only by its ID and root-cause category. Never copy its numbers, ratings, sampling rates, machine, line or part names.
- Write plain English. Do not write data field names.
- TIMING IS WRITTEN BY THE SYSTEM, NOT BY YOU. The report already states every time, duration and the order of events (onset, drift alert, first reject) from the ledger. Never write a clock time, a number of minutes, hours or seconds, or words that state an order of events (before, after, earlier, later, prior to, preceded, followed by, subsequent). Explain only WHY.
- Part IDs: in D4 you may cite only the part at vibration onset, the part at the drift alert and the first confirmed reject part, each next to its own role (e.g. "the drift alert part L47-0063"). Citing no part IDs is fine.
- The cause is not proven. Write the hypothesis as something for the team to confirm, e.g. "likely ... ; to be confirmed by ...".
- hypothesis: 2-3 sentences. Name the likely physical cause and how it produces the defect, name the leading signal and its correlation r with the anomaly score, and say that the other sensors did not change.
- why_steps_2_to_5: the system writes 5-Why step 1 from the ledger (given below as STEP 1). Write exactly 4 more short steps, each "Why ...? Because ...", continuing from step 1 down to a system cause (a missing check or rule). Step 2 asks why the leading signal rose, and answers with the machine (fixture, clamp, tooling).
- escape_reason: 1-2 sentences on WHY defective parts got past the plant's controls (for example: no rule linked the drift alert to holding the lot, passed parts in the drift window were not quarantined, damaged parts scored below the reject threshold). Do not say when parts reached the customer (NOT KNOWN).
- similar_case_id: the id of the past case that matches best, or "none".
- KNOWN PATTERN (if given) was matched by the system in the knowledge base of signed 8Ds: same leading signal and defect type. Use it as a hint for the type of cause and fix only; the FACTS decide. Do not copy its wording, numbers or codes.
Return JSON only."""


def schema(case_ids: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "hypothesis": {"type": "string", "minLength": 40, "maxLength": 700},
            "why_steps_2_to_5": {"type": "array", "minItems": 4, "maxItems": 4,
                         "items": {"type": "string", "minLength": 10, "maxLength": 300}},
            "escape_reason": {"type": "string", "minLength": 20, "maxLength": 500},
            "similar_case_id": {"type": "string", "enum": [*case_ids, "none"]},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        },
        "required": ["hypothesis", "why_steps_2_to_5", "escape_reason", "similar_case_id", "confidence"],
        "additionalProperties": False,
    }


def _case_text(c: dict) -> str:
    return (f"--- PAST CASE {c['id']} (defect: {c.get('defect')}; leading signal: {c.get('leading_signal')}; "
            f"root cause category: {c.get('root_cause_category')})\n{c['body']}")


def pattern_text(pattern: dict | None) -> str:
    """KNOWN PATTERN block: matched in Python (nirikshak/oem/kb.py); no counts, so none can be copied."""
    if not pattern:
        return "(no known pattern for this leading signal and defect type)"
    return (f"{pattern['label']}. Most common root-cause category: {pattern['root_cause_category']}. "
            f"Most common corrective action: {pattern['corrective_action']}")


def messages(brief: dict, cases: list[dict], pattern: dict | None = None) -> list[dict]:
    past = "\n\n".join(_case_text(c) for c in cases) or "(no past case with this leading signal)"
    user = (f"{prompt_facts(brief)}\n\nSTEP 1 (written by the system): {why_step1(brief)}\n\n"
            f"PAST CASES:\n{past}\n\nKNOWN PATTERN:\n{pattern_text(pattern)}\n\nWrite the D4 JSON.")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
