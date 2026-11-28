"""SHA-256 hash chain over the `parts` table.

row_hash = sha256( canonical_json(row fields) + prev_hash )

- canonical_json: every column in PART_FIELDS, keys sorted, compact
  separators, ASCII only. Floats use Python's shortest round-trip repr, which
  survives the trip through SQLite REAL unchanged.
- prev_hash: row_hash of the previous row by seq, or "GENESIS" for the first.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .db import OPERATOR_LABELS, PART_FIELDS, SHIFTS, VERDICTS

GENESIS = "GENESIS"

_REQUIRED = ("part_id", "lot_id", "recipe", "shift", "image_sha256", "score", "verdict")
_FLOAT_FIELDS = ("score", "vib_rms", "current_a", "temp_c")


def canonical_json(fields: dict[str, Any]) -> str:
    payload = {k: fields.get(k) for k in PART_FIELDS}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_row_hash(fields: dict[str, Any], prev_hash: str) -> str:
    data = (canonical_json(fields) + prev_hash).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _normalise(fields: dict[str, Any]) -> dict[str, Any]:
    unknown = set(fields) - set(PART_FIELDS)
    if unknown:
        raise ValueError(f"unknown part fields: {sorted(unknown)}")
    missing = [k for k in _REQUIRED if fields.get(k) is None]
    if missing:
        raise ValueError(f"missing required part fields: {missing}")

    row = {k: fields.get(k) for k in PART_FIELDS}
    if row["ts"] is None:
        row["ts"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    if row["verdict"] not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}, got {row['verdict']!r}")
    if row["shift"] not in SHIFTS:
        raise ValueError(f"shift must be one of {SHIFTS}, got {row['shift']!r}")
    if row["operator_label"] is not None and row["operator_label"] not in OPERATOR_LABELS:
        raise ValueError(
            f"operator_label must be one of {OPERATOR_LABELS} or None, "
            f"got {row['operator_label']!r}"
        )
    # Store floats as floats so the hashed JSON matches what SQLite returns.
    for k in _FLOAT_FIELDS:
        if row[k] is not None:
            row[k] = float(row[k])
    return row


def append_part(conn: sqlite3.Connection, **fields: Any) -> str:
    """Append one inspected part to the ledger and return its row_hash.

    Reading the chain head and inserting happen in one BEGIN IMMEDIATE
    transaction, so two writers cannot both link to the same previous row.
    """
    row = _normalise(fields)
    conn.execute("BEGIN IMMEDIATE")
    try:
        last = conn.execute(
            "SELECT row_hash FROM parts ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev_hash = last[0] if last else GENESIS
        row_hash = compute_row_hash(row, prev_hash)
        cols = (*PART_FIELDS, "prev_hash", "row_hash")
        conn.execute(
            f"INSERT INTO parts ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [row[k] for k in PART_FIELDS] + [prev_hash, row_hash],
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return row_hash


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    rows_checked: int
    bad_part_id: str | None = None
    bad_seq: int | None = None
    reason: str | None = None

    def __bool__(self) -> bool:
        return self.ok


def verify_chain(conn: sqlite3.Connection) -> ChainReport:
    """Recompute every row_hash and check every prev_hash link, in seq order.

    Stops at the first broken row and reports which row and why.
    """
    cols = ("seq", *PART_FIELDS, "prev_hash", "row_hash")
    cur = conn.execute(f"SELECT {', '.join(cols)} FROM parts ORDER BY seq")
    expected_prev = GENESIS
    checked = 0
    for values in cur:
        row = dict(zip(cols, values))
        if row["prev_hash"] != expected_prev:
            return ChainReport(
                False, checked, row["part_id"], row["seq"],
                f"prev_hash link broken: stored {row['prev_hash'][:12]}..., "
                f"expected {expected_prev[:12]}... (row before it was edited, "
                f"deleted or inserted)",
            )
        recomputed = compute_row_hash(row, row["prev_hash"])
        if recomputed != row["row_hash"]:
            return ChainReport(
                False, checked, row["part_id"], row["seq"],
                f"row_hash mismatch: stored {row['row_hash'][:12]}..., "
                f"recomputed {recomputed[:12]}... (row contents were edited)",
            )
        expected_prev = row["row_hash"]
        checked += 1
    return ChainReport(True, checked)
