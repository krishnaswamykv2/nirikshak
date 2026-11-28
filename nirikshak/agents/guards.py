"""Checks on LLM output before it can enter an 8D: JSON + schema, numbers, part IDs.

number_guard: every number in the LLM's text must equal a value in the facts brief up to the
number's own rounding (9.5 -> "9.5" or "10"; 0.78 -> "0.78" or "0.8"), or be a small count
(<= SMALL_COUNT, e.g. "5 whys", "3 shifts"). Clock times (HH:MM) must be times in the brief.
Part IDs, lot IDs, 8D IDs and ISO dates are matched as IDs, not as numbers.

id_guard: every part ID (L47-0103) and lot ID (L47) must exist in the ledger; every 8D ID
must be one of the retrieved past cases.
"""
from __future__ import annotations

import json
import re

import jsonschema

SMALL_COUNT = 10

PART_RE = re.compile(r"\bL\d+-\d{4}\b")
LOT_RE = re.compile(r"\bL\d+\b")
CASE_RE = re.compile(r"\b8D-\d{4}-\d{3}\b")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
NUM_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")   # not part of a word like M8, D5, gemma3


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
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in strings(v)]
    return []


def _strip_ids(text: str) -> str:
    for rx in (CASE_RE, PART_RE, DATE_RE, LOT_RE):
        text = rx.sub(" ", text)
    return text


def _hhmm(t: str) -> str:
    h, m = t.split(":")[:2]
    return f"{int(h):02d}:{m}"


def allowed_values(brief: dict) -> tuple[list[float], set[str]]:
    """Numbers and HH:MM times that the brief makes available to the LLM."""
    nums: list[float] = []
    times: set[str] = set()
    for v in brief.values():
        for item in (v if isinstance(v, list) else [v]):
            if isinstance(item, bool) or item is None:
                continue
            if isinstance(item, (int, float)):
                nums.append(float(item))
            elif isinstance(item, str):
                times |= {_hhmm(t) for t in TIME_RE.findall(item)}
                nums += [float(n) for n in NUM_RE.findall(TIME_RE.sub(" ", _strip_ids(item)))]
    return nums, times


def _matches(token: str, allowed: list[float]) -> bool:
    x = float(token)
    decimals = len(token.split(".")[1]) if "." in token else 0
    tol = 0.5 * 10 ** -decimals + 1e-9
    if decimals == 0 and x <= SMALL_COUNT:
        return True
    return any(abs(x - v) <= tol for v in allowed)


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
    if errs:
        raise GuardError("; ".join(errs) + f" (in {'; '.join(where)}). Use only numbers and times that "
                         "appear in FACTS (for minutes between events use the *_min values); do not copy "
                         "numbers from the past case.")


def id_guard(obj: dict, part_ids: set[str], lot_ids: set[str], case_ids: set[str]) -> None:
    text = "\n".join(strings(obj))
    bad_parts = [p for p in PART_RE.findall(text) if p not in part_ids]
    bad_cases = [c for c in CASE_RE.findall(text) if c not in case_ids]
    bad_lots = [lot for lot in LOT_RE.findall(_strip_ids_keep_lots(text)) if lot not in lot_ids]
    errs = []
    if bad_parts:
        errs.append(f"part IDs not in the ledger: {', '.join(dict.fromkeys(bad_parts))}")
    if bad_lots:
        errs.append(f"lot IDs not in the ledger: {', '.join(dict.fromkeys(bad_lots))}")
    if bad_cases:
        errs.append(f"8D IDs not among the retrieved past cases: {', '.join(dict.fromkeys(bad_cases))}")
    if errs:
        raise GuardError("; ".join(errs) + ". Use only IDs that appear in FACTS or PAST CASES.")


def _strip_ids_keep_lots(text: str) -> str:
    for rx in (CASE_RE, PART_RE, DATE_RE):
        text = rx.sub(" ", text)
    return text


def check(raw: str, schema: dict, brief: dict, part_ids: set[str], lot_ids: set[str],
          case_ids: set[str]) -> dict:
    """Parse + all guards. Returns the object or raises GuardError with a message for the retry."""
    obj = parse_json(raw)
    check_schema(obj, schema)
    errs = []
    for g in (lambda: number_guard(obj, brief), lambda: id_guard(obj, part_ids, lot_ids, case_ids)):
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
