"""Template narrative per leading signal, for 8Ds drafted without an LLM.

The sample 8D (samples/lot47_8d.json) is written for a vibration-led drift (fixture clamp wear).
A drift led by temperature or motor current needs a different template story, or the draft would
blame a clamp for a coolant fault. These are template texts (like the sample), for the team to review;
no number in them: every number in an 8D still comes from the ledger (data_source._fill_report).

`root_cause_category` uses the same vocabulary as the past-8D front matter, so a signed 8D can join
the failure-pattern knowledge base (nirikshak/oem/kb.py).
"""
from __future__ import annotations

# Keys used by data_source._fill_report. vib_rms keeps the sample 8D's own text (only the category is new).
SIGNAL_TEMPLATES: dict[str, dict] = {
    "vib_rms": {
        "root_cause_category": "machine - fixture wear",
    },
    "temp_c": {
        "root_cause_category": "machine - coolant / thermal",
        "hypothesis": ("a coolant or motor cooling fault raised the process temperature; thermal growth of the "
                       "tooling and part changed the thread form."),
        "five_why": [
            "Why damaged threads? The thread form changed while the process ran hot.",
            "Why hot? Coolant temperature rose at the forming station.",
            "Why did coolant warm up? The chiller lost capacity (blocked filter or failing pump, to confirm).",
            "Why not caught? No temperature alarm or trend limit on the station.",
            "Why escaped? Parts in the drift window scored below the reject threshold, and the drift alert "
            "was not tied to a dispatch hold.",
        ],
        "d5": [
            ("Clean the chiller, replace the filter and check the pump; add a coolant temperature alarm",
             "A. Khan", 4),
            ("Drift alert automatically places current lot on dispatch hold", "R. Iyer", 7),
            ("Review reject threshold for recipe screw using labelled thread-damage images", "R. Iyer", 11),
        ],
        "d6_summary": ("Validation plan: run 3 shifts once the chiller is serviced and confirm the rolling PASS "
                       "score and temperature stay at baseline."),
        "d7": [
            ("Chiller filter and pump check added to the monthly PM (all lines)", "A. Khan", 17),
            ("Update PFMEA and control plan: process temperature as a monitored characteristic", "R. Iyer", 17),
            ("Operator training: response to drift alerts", "S. Patil", 14),
        ],
    },
    "current_a": {
        "root_cause_category": "machine - tool wear",
        "hypothesis": ("a worn forming tool needed more force, which raised the motor current and marked the "
                       "part surface."),
        "five_why": [
            "Why damaged surfaces? The forming tool marked the part during forming.",
            "Why marked? The tool edge was worn and needed more force.",
            "Why worn? The tool ran past its service life.",
            "Why not caught? No stroke counter or tool-life limit on the station.",
            "Why escaped? Parts in the drift window scored below the reject threshold, and the drift alert "
            "was not tied to a dispatch hold.",
        ],
        "d5": [
            ("Replace the forming tool; fit a stroke counter with a stop at rated tool life", "A. Khan", 4),
            ("Drift alert automatically places current lot on dispatch hold", "R. Iyer", 7),
            ("Review reject threshold for recipe screw using labelled surface-damage images", "R. Iyer", 11),
        ],
        "d6_summary": ("Validation plan: run 3 shifts with the new tool and confirm the rolling PASS score and "
                       "motor current stay at baseline."),
        "d7": [
            ("Tool-life limits on all forming stations", "A. Khan", 17),
            ("Update PFMEA and control plan: motor current as a monitored characteristic", "R. Iyer", 17),
            ("Operator training: response to drift alerts", "S. Patil", 14),
        ],
    },
    "none": {
        "root_cause_category": "unknown - to be confirmed",
    },
}


def template_for(signal: str | None) -> dict:
    return SIGNAL_TEMPLATES.get(signal or "none", SIGNAL_TEMPLATES["none"])


def hypothesis_for(signal: str | None, default: str) -> str:
    return template_for(signal).get("hypothesis", default)
