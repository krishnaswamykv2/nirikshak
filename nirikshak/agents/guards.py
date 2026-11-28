"""Checks on LLM output before it can enter an 8D. All must pass; any failure -> retry/fallback.

parse_json + check_schema: valid JSON that matches the step's JSON schema.

number_guard: every number in the LLM's text must equal a value in the facts brief up to the
number's own rounding (9.5 -> "9.5" or "10"; 0.78 -> "0.78" or "0.8"), or be a small count
(<= SMALL_COUNT, e.g. "3 shifts"). Clock times (HH:MM) must be times in the brief.
Part IDs, lot IDs, 8D IDs and ISO dates are matched as IDs, not as numbers.

past_case_guard: no number or code (machine / line / part code such as TR-2, M8, L112) that
appears in a retrieved past 8D may appear in the LLM text unless the facts brief has it too.
The small-count exemption does NOT apply here ("1 in 50", "occurrence 6" are rejected).
Past cases may be cited only by ID and root-cause category. ("5-Why" is a method name, ignored.)

id_guard: every part ID (L47-0103) and lot ID (L47) must exist in the ledger; every 8D ID
must be one of the retrieved past cases.

field_name_guard: no snake_case identifiers (alert_time, first_confirmed_reject_time) in the
text, except sensor names, operator label values and defect-type names.

what_row_guard (D2 What row): Is names every defect type seen in the confirmed rejects, Is-not
names every type not seen, and neither names a type from the other side.

timing_guard: no clock time, duration (minutes / hours / seconds) or order-of-events word
(before, after, earlier, later, ...) in any LLM field. Python writes all timing sentences.

part_role_guard: part IDs per field. D2 What: only confirmed real_defect rejects in the drift
window. D4: only the onset, drift-alert and first-reject parts, each with its own role word
nearest to it in the sentence. D5-D7: none.
"""
from __future__ import annotations

import json
import re

import jsonschema

from nirikshak.drift.engine import SENSORS

SMALL_COUNT = 10

PART_RE = re.compile(r"\bL\d+-\d{4}\b")
LOT_RE = re.compile(r"\bL\d+\b")
CASE_RE = re.compile(r"\b8D-\d{4}-\d{3}\b")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
# not part of a word like M8, D5, gemma3; "6,000" is one number
NUM_RE = re.compile(r"(?<![\w.,])\d{1,3}(?:,\d{3})+(?![\w,])|(?<![\w.])\d+(?:\.\d+)?(?![\w])")
CODE_RE = re.compile(r"\b(?!D[1-8]\b)[A-Z]{1,4}-?\d+[A-Za-z]?\b")       # TR-2, H-1, M8, L112
WHY_RE = re.compile(r"\b5[- ]?whys?\b", re.IGNORECASE)
SNAKE_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
# Ratings and sampling rates: never in the facts brief, so always copied or invented.
RATING_RE = re.compile(r"\b(?:occurrence|severity|detection|RPN|rating)\b[^.;\n\d]{0,25}\d"
                       r"|\b\d+(?:\.\d+)?\s*(?:->|→|to)\s*\d+\s*\)?\s*(?:rating|occurrence|severity|detection)"
                       r"|\b\d+\s*(?:->|→)\s*\d+\b"
                       r"|\b\d+\s+(?:in|out of)\s+\d+\b", re.IGNORECASE)
LABEL_VALUES = {"real_defect", "false_alarm"}


class GuardError(ValueError):
    pass


def parse_json(raw: str) -> dict:
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as e:
        raise GuardError(f"Output is not valid JSON ({e.msg} at char {e.pos}).") from None
    if not isinstance(obj, dict):
        raise GuardError("Output must be a JSON object.")
    return obj


def check_schema(obj: dict, schema: dict) -> None:
    errs = sorted(jsonschema.Draft202012Validator(schema).iter_errors(obj), key=lambda e: list(e.path))
    if errs:
        msgs = [f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errs[:5]]
        raise GuardError("Schema errors: " + "; ".join(msgs))


def strings(obj) -> list[str]:
    """All string values in a JSON object, recursively."""
    return [s for _, s in _paths(obj)]


def _paths(obj, path=""):
    """(path, string) for every string value, e.g. ("five_why[2]", "Why ...")."""
    if isinstance(obj, str):
        yield path or "(root)", obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _paths(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _paths(v, f"{path}[{i}]")


def _sub(text: str, *rxs) -> str:
    for rx in rxs:
        text = rx.sub(" ", text)
    return text


def _strip_ids(text: str) -> str:
    return _sub(text, CASE_RE, PART_RE, DATE_RE, LOT_RE)


def _num(token: str) -> float:
    return float(token.replace(",", ""))


def _hhmm(t: str) -> str:
    h, m = t.split(":")[:2]
    return f"{int(h):02d}:{m}"


def _brief_items(brief: dict):
    for v in brief.values():
        if isinstance(v, dict):
            yield from v.keys()
            yield from v.values()
        elif isinstance(v, list):
            yield from v
        else:
            yield v


def allowed_values(brief: dict) -> tuple[list[float], set[str]]:
    """Numbers and HH:MM times that the brief makes available to the LLM."""
    nums: list[float] = []
    times: set[str] = set()
    for item in _brief_items(brief):
        if isinstance(item, bool) or item is None:
            continue
        if isinstance(item, (int, float)):
            nums.append(float(item))
        elif isinstance(item, str):
            times |= {_hhmm(t) for t in TIME_RE.findall(item)}
            nums += [_num(n) for n in NUM_RE.findall(TIME_RE.sub(" ", _strip_ids(item)))]
    return nums, times


def _in_brief(token: str, allowed: list[float]) -> bool:
    x = _num(token)
    decimals = len(token.split(".")[1]) if "." in token else 0
    tol = 0.5 * 10 ** -decimals + 1e-9
    return any(abs(x - v) <= tol for v in allowed)


def _matches(token: str, allowed: list[float]) -> bool:
    if "." not in token and _num(token) <= SMALL_COUNT:
        return True
    return _in_brief(token, allowed)


def _fail(errs: list[str], where: list[str], advice: str) -> None:
    if errs:
        raise GuardError("; ".join(errs) + f" (in {'; '.join(where)}). {advice}")


def number_guard(obj: dict, brief: dict) -> None:
    nums, times = allowed_values(brief)
    bad_nums, bad_times, where = [], [], []
    for path, s in _paths(obj):
        s2 = _strip_ids(s)
        bt = [t for t in TIME_RE.findall(s2) if _hhmm(t) not in times]
        bn = [n for n in NUM_RE.findall(TIME_RE.sub(" ", s2)) if not _matches(n, nums)]
        if bt or bn:
            where.append(f"{path}: \"{s}\"")
        bad_times += bt
        bad_nums += bn
    errs = []
    if bad_nums:
        errs.append(f"numbers not in FACTS: {', '.join(dict.fromkeys(bad_nums))}")
    if bad_times:
        errs.append(f"times not in FACTS: {', '.join(dict.fromkeys(bad_times))}")
    _fail(errs, where, "Use only numbers and times that appear in FACTS (for minutes between events use "
                       "the 'Minutes from ...' facts); do not copy numbers from the past case.")


def _case_text(c: dict) -> str:
    meta = " ".join(str(v) for k, v in c.items() if k not in ("id", "body", "file", "overlap"))
    return f"{meta}\n{c.get('body', '')}"


def past_tokens(cases: list[dict]) -> tuple[set[float], set[str]]:
    """Numbers and codes that appear in the past cases (case IDs and '5-Why' excluded)."""
    nums: set[float] = set()
    codes: set[str] = set()
    for c in cases:
        text = _sub(_case_text(c), CASE_RE, WHY_RE, DATE_RE)
        codes |= set(CODE_RE.findall(text))
        nums |= {_num(n) for n in NUM_RE.findall(_sub(text, CODE_RE, TIME_RE))}
    return nums, codes


def past_case_guard(obj: dict, brief: dict, cases: list[dict]) -> None:
    past_nums, past_codes = past_tokens(cases)
    nums, _ = allowed_values(brief)
    brief_codes = {c for item in _brief_items(brief) if isinstance(item, str)
                   for c in CODE_RE.findall(_sub(item, PART_RE))}
    bad_nums, bad_codes, bad_rates, where = [], [], [], []
    for path, s in _paths(obj):
        s2 = _sub(s, CASE_RE, PART_RE, DATE_RE, WHY_RE)
        bc = [c for c in CODE_RE.findall(s2) if c in past_codes and c not in brief_codes]
        bn = [n for n in NUM_RE.findall(_sub(s2, CODE_RE, TIME_RE))
              if _num(n) in past_nums and not _in_brief(n, nums)]
        br = [m.group(0) for m in RATING_RE.finditer(_sub(s2, TIME_RE))]
        if bc or bn or br:
            where.append(f"{path}: \"{s}\"")
        bad_codes += bc
        bad_nums += bn
        bad_rates += br
    errs = []
    if bad_rates:
        errs.append(f"ratings or sampling rates (not in FACTS): {', '.join(dict.fromkeys(bad_rates))}")
    if bad_nums:
        errs.append(f"numbers copied from the past case: {', '.join(dict.fromkeys(bad_nums))}")
    if bad_codes:
        errs.append(f"machine/line/part codes copied from the past case: {', '.join(dict.fromkeys(bad_codes))}")
    _fail(errs, where, "Cite a past case only by its ID and root-cause category. Do not copy its numbers, "
                       "ratings, sampling rates, machine, line or part names into this report.")


def id_guard(obj: dict, part_ids: set[str], lot_ids: set[str], case_ids: set[str]) -> None:
    text = "\n".join(strings(obj))
    bad_parts = [p for p in PART_RE.findall(text) if p not in part_ids]
    bad_cases = [c for c in CASE_RE.findall(text) if c not in case_ids]
    bad_lots = [lot for lot in LOT_RE.findall(_sub(text, CASE_RE, PART_RE, DATE_RE)) if lot not in lot_ids]
    errs = []
    if bad_parts:
        errs.append(f"part IDs not in the ledger: {', '.join(dict.fromkeys(bad_parts))}")
    if bad_lots:
        errs.append(f"lot IDs not in the ledger: {', '.join(dict.fromkeys(bad_lots))}")
    if bad_cases:
        errs.append(f"8D IDs not among the retrieved past cases: {', '.join(dict.fromkeys(bad_cases))}")
    if errs:
        raise GuardError("; ".join(errs) + ". Use only IDs that appear in FACTS or PAST CASES.")


def _defect_types(brief: dict) -> tuple[list[str], list[str]]:
    return list(brief.get("defect_types_seen") or {}), list(brief.get("defect_types_not_seen") or [])


def field_name_guard(obj: dict, brief: dict) -> None:
    seen, not_seen = _defect_types(brief)
    ok = set(SENSORS) | LABEL_VALUES | set(seen) | set(not_seen)
    bad, where = [], []
    for path, s in _paths(obj):
        b = [w for w in SNAKE_RE.findall(s) if w not in ok]
        if b:
            bad += b
            where.append(f"{path}: \"{s}\"")
    _fail([f"field names in the text: {', '.join(dict.fromkeys(bad))}"] if bad else [], where,
          "Write plain English (e.g. 'the drift alert at 15:06'), not data field names.")


def _norm(s: str) -> str:
    return " ".join(s.lower().replace("_", " ").replace("-", " ").split())


def what_row_guard(obj: dict, brief: dict) -> None:
    if "what_is" not in obj:
        return
    seen, not_seen = _defect_types(brief)
    if not seen:
        return
    is_, is_not = _norm(obj["what_is"]), _norm(obj["what_is_not"])
    errs = []
    if miss := [t for t in seen if _norm(t) not in is_]:
        errs.append(f"what_is must name every defect type seen in the confirmed rejects; missing {', '.join(miss)}")
    if miss := [t for t in not_seen if _norm(t) not in is_not]:
        errs.append(f"what_is_not must name every defect type not seen; missing {', '.join(miss)}")
    if wrong := [t for t in seen if _norm(t) in is_not]:
        errs.append(f"what_is_not names types that were seen: {', '.join(wrong)}")
    if wrong := [t for t in not_seen if _norm(t) in is_]:
        errs.append(f"what_is names types that were not seen: {', '.join(wrong)}")
    if errs:
        raise GuardError("; ".join(errs) + f". Seen: {', '.join(seen)}. Not seen: {', '.join(not_seen)}.")


TIMEWORD_RE = re.compile(
    r"\b\d{1,2}:\d{2}(?::\d{2})?\b"                                         # clock time
    r"|\b(?:minutes?|mins?|hours?|hrs?|seconds?|secs?)\b"                   # durations (any, with or without number)
    r"|\b\d+(?:\.\d+)?\s*(?:h|s)\b"
    r"|\b(?:before|after|earlier|later|prior to|preceded|precedes|preceding|followed by|subsequent(?:ly)?"
    r"|afterwards|beforehand)\b", re.IGNORECASE)


def timing_guard(obj: dict) -> None:
    """Times, durations and order of events are written by Python, never by the LLM."""
    bad, where = [], []
    for path, s in _paths(obj):
        b = [m.group(0) for m in TIMEWORD_RE.finditer(_sub(s, PART_RE, CASE_RE, DATE_RE))]
        if b:
            bad += b
            where.append(f"{path}: \"{s}\"")
    _fail([f"times, durations or order-of-events words: {', '.join(dict.fromkeys(bad))}"] if bad else [], where,
          "The system writes every time, duration and the order of events from the ledger. Explain only WHY; "
          "leave out clock times, minutes/hours/seconds and before/after/earlier/later.")


D4_FIELDS = ("hypothesis", "why_steps_2_to_5", "escape_reason")
ROLE_RE = {
    "onset": re.compile(r"\bonset\b|left (?:its )?baseline|started rising|began rising", re.IGNORECASE),
    "alert": re.compile(r"\balert", re.IGNORECASE),
    "reject": re.compile(r"\breject", re.IGNORECASE),
}
ROLE_NAME = {"onset": "vibration onset part", "alert": "drift alert part", "reject": "first confirmed reject part"}


def part_role_guard(obj: dict, brief: dict) -> None:
    """Part IDs per field: D2 What -> only confirmed real_defect rejects in the window; D4 -> only the
    onset, alert and first-reject parts, each next to its own role word; other fields -> none."""
    roles = {brief.get("onset_part"): "onset", brief.get("alert_part"): "alert",
             brief.get("first_confirmed_reject_part"): "reject"}
    roles.pop(None, None)
    confirmed = set(brief.get("confirmed_reject_parts") or [])
    errs, where = [], []
    for path, s in _paths(obj):
        field = path.split("[")[0].split(".")[0]
        for sent in re.split(r"(?<=[.;!?])\s+", s):
            for m in PART_RE.finditer(sent):
                pid, err = m.group(0), None
                if field in ("what_is", "what_is_not"):
                    if pid not in confirmed:
                        err = f"{pid} is not a confirmed real-defect reject in the drift window (D2 What)"
                elif field in D4_FIELDS:
                    if pid not in roles:
                        err = f"{pid} is not the onset, drift alert or first confirmed reject part (D4)"
                    else:
                        hits = [(abs(k.start() - m.start()), r) for r, rx in ROLE_RE.items()
                                for k in rx.finditer(sent)]
                        nearest = min(hits)[1] if hits else None
                        if nearest != roles[pid]:
                            err = (f"{pid} is the {ROLE_NAME[roles[pid]]} but is cited "
                                   f"{'as the ' + ROLE_NAME[nearest] if nearest else 'without its role'}")
                else:
                    err = f"{pid}: do not cite part IDs in {field}"
                if err:
                    errs.append(err)
                    where.append(f"{path}: \"{s}\"")
    _fail(errs, list(dict.fromkeys(where)),
          "Cite a part only in its own role, or leave part IDs out.")


def check(raw: str, schema: dict, brief: dict, part_ids: set[str], lot_ids: set[str],
          cases: list[dict]) -> dict:
    """Parse + all guards. Returns the object or raises GuardError with every failure for the retry."""
    obj = parse_json(raw)
    check_schema(obj, schema)
    case_ids = {c["id"] for c in cases}
    errs = []
    for g in (lambda: number_guard(obj, brief), lambda: past_case_guard(obj, brief, cases),
              lambda: id_guard(obj, part_ids, lot_ids, case_ids), lambda: field_name_guard(obj, brief),
              lambda: what_row_guard(obj, brief), lambda: timing_guard(obj),
              lambda: part_role_guard(obj, brief)):
        try:
            g()
        except GuardError as e:
            errs.append(str(e))
    if errs:
        raise GuardError(" ".join(errs))
    return obj


# --- guarded LLM call: try, retry once with the guard's error, else give up -------------

class Attempt(dict):
    """{"raw": <LLM text>, "error": <guard error or None>}"""


def ask(llm, step: str, messages: list[dict], schema: dict, validate, retries: int = 1):
    """Call the LLM; validate(raw) -> obj or raises GuardError. Returns (obj | None, attempts).

    On a guard failure the LLM gets its own answer back with the error and one more try.
    LLMError (Ollama down / timeout) is not caught: the caller decides the fallback.
    """
    attempts: list[Attempt] = []
    msgs = list(messages)
    for _ in range(retries + 1):
        raw = llm.chat(msgs, schema, step=step)
        try:
            obj = validate(raw)
            attempts.append(Attempt(raw=raw, error=None))
            return obj, attempts
        except GuardError as e:
            attempts.append(Attempt(raw=raw, error=str(e)))
            msgs = msgs + [{"role": "assistant", "content": raw},
                           {"role": "user", "content": f"Your answer was rejected: {e} "
                                                       f"Write the whole JSON again, fixing this."}]
    return None, attempts
