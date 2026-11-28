"""Trace agent: complaint text -> {lot_id, defect_description, quantity}.

The regex (data_source.parse_lot) wins on the lot when both find one; a quantity found by
regex wins too. If the LLM fails, the defect is the complaint text after the lot and quantity.
"""
from __future__ import annotations

import re

from nirikshak import data_source as ds
from nirikshak.agents import guards

SCHEMA = {
    "type": "object",
    "properties": {
        "lot_id": {"type": "string", "description": "lot number as written, e.g. L47"},
        "defect_description": {"type": "string", "minLength": 3, "maxLength": 120},
        "quantity": {"type": ["integer", "null"], "minimum": 0},
    },
    "required": ["lot_id", "defect_description", "quantity"],
    "additionalProperties": False,
}

SYSTEM = ("You extract fields from a customer complaint about manufactured parts. "
          "Return JSON only. lot_id: the lot number, written as L<number>. defect_description: the defect "
          "in a few words, without the quantity or lot. quantity: number of defective parts reported, or "
          "null if not given.")


def regex_parse(text: str) -> dict:
    lot = ds.parse_lot(text)
    rest = re.sub(r"\blot\s*[-#:]?\s*L?\d+\s*[:,-]?", " ", text, flags=re.IGNORECASE)
    m = re.search(r"\b(\d+)\s+(?:x\s+)?([a-z]+)", rest, re.IGNORECASE)
    qty = int(m.group(1)) if m else None
    defect = rest
    if m:
        defect = rest[m.end():]                 # "3 screws with damaged threads" -> "with damaged threads"
        defect = re.sub(r"^\s*(with|having|showing|that have)\s+", "", defect, flags=re.IGNORECASE)
    defect = " ".join(defect.split()).strip(" .:-") or " ".join(text.split())
    return {"lot_id": lot, "defect_description": defect, "quantity": qty}


def _norm_lot(s: str | None) -> str | None:
    return ds.parse_lot(f"lot {s}") if s else None


def run(llm, text: str) -> tuple[dict, list, str]:
    """Returns (trace, attempts, written_by_note). LLMError propagates."""
    rx = regex_parse(text)
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": f"COMPLAINT: {text}"}]

    def validate(raw):
        obj = guards.parse_json(raw)
        guards.check_schema(obj, SCHEMA)
        return obj

    obj, attempts = guards.ask(llm, "trace", msgs, SCHEMA, validate)
    if obj is None:
        return rx, attempts, "regex (LLM fallback)"
    out = {"lot_id": rx["lot_id"] or _norm_lot(obj["lot_id"]),
           "defect_description": obj["defect_description"].strip(),
           "quantity": rx["quantity"] if rx["quantity"] is not None else obj["quantity"]}
    if rx["lot_id"] and _norm_lot(obj["lot_id"]) != rx["lot_id"]:
        out["conflict"] = f"LLM read lot {obj['lot_id']!r}; regex {rx['lot_id']} kept"
    return out, attempts, llm.model
