"""SHA-256 hash chains over the `parts` and `labels` tables.

Each table has its own chain, built the same way:

    row_hash = sha256( canonical_json(row fields) + prev_hash )

- canonical_json: the table's hashed columns (PART_FIELDS or LABEL_FIELDS),
  keys sorted, compact separators, ASCII only. Floats use Python's shortest
  round-trip repr, which survives the trip through SQLite REAL unchanged.
- prev_hash: row_hash of the previous row in the same table by seq, or
  "GENESIS" for the first.

`parts` rows are never updated. Operator labels arrive after inspection, so
they are appended to `labels`; a correction is a new label row, and a part's
current label is its most recent one.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .db import LABEL_FIELDS, OPERATOR_LABELS, PART_FIELDS, SHIFTS, VERDICTS

GENESIS = "GENESIS"

_PART_REQUIRED = ("part_id", "lot_id", "recipe", "shift", "image_sha256", "score", "verdict")
_PART_FLOATS = ("score", "vib_rms", "current_a", "temp_c")

# table name -> hashed columns. Chain order is the order verify_chain checks.
CHAINS: dict[str, tuple[str, ...]] = {"parts": PART_FIELDS, "labels": LABEL_FIELDS}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def canonical_json(fields: dict[str, Any], columns: tuple[str, ...] = PART_FIELDS) -> str:
    payload = {k: fields.get(k) for k in columns}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_row_hash(
    fields: dict[str, Any], prev_hash: str, columns: tuple[str, ...] = PART_FIELDS
) -> str:
    data = (canonical_json(fields, columns) + prev_hash).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _append(conn: sqlite3.Connection, table: str, row: dict[str, Any], check=None,
            columns: tuple[str, ...] | None = None) -> str:
    """Link `row` to the head of `table`'s chain and insert it atomically.

    BEGIN IMMEDIATE takes the write lock before the head is read, so two
    writers cannot both link to the same previous row. `check(conn)` runs
    inside the transaction for validation that needs the database.
    `columns` = hashed columns (default: CHAINS[table]); lets other databases
    (e.g. the OEM knowledge base) use the same hashing rule.
    """
    columns = columns or CHAINS[table]
    conn.execute("BEGIN IMMEDIATE")
    try:
        if check is not None:
            check(conn)
        last = conn.execute(
            f"SELECT row_hash FROM {table} ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev_hash = last[0] if last else GENESIS
        row_hash = compute_row_hash(row, prev_hash, columns)
        cols = (*columns, "prev_hash", "row_hash")
        conn.execute(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [row[k] for k in columns] + [prev_hash, row_hash],
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return row_hash


def _check_fields(fields: dict[str, Any], allowed: tuple[str, ...], required: tuple[str, ...]):
    unknown = set(fields) - set(allowed)
    if unknown:
        raise ValueError(f"unknown fields: {sorted(unknown)}")
    missing = [k for k in required if fields.get(k) is None]
    if missing:
        raise ValueError(f"missing required fields: {missing}")


def append_part(conn: sqlite3.Connection, **fields: Any) -> str:
    """Append one inspected part to the ledger and return its row_hash."""
    _check_fields(fields, PART_FIELDS, _PART_REQUIRED)
    row = {k: fields.get(k) for k in PART_FIELDS}
    if row["ts"] is None:
        row["ts"] = _now()
    if row["verdict"] not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}, got {row['verdict']!r}")
    if row["shift"] not in SHIFTS:
        raise ValueError(f"shift must be one of {SHIFTS}, got {row['shift']!r}")
    # Store floats as floats so the hashed JSON matches what SQLite returns.
    for k in _PART_FLOATS:
        if row[k] is not None:
            row[k] = float(row[k])
    return _append(conn, "parts", row)


def append_label(
    conn: sqlite3.Connection,
    part_id: str,
    label: str,
    labelled_by: str,
    ts: str | None = None,
) -> str:
    """Append an operator label for an existing part and return its row_hash."""
    row = {"part_id": part_id, "label": label, "labelled_by": labelled_by, "ts": ts or _now()}
    _check_fields(row, LABEL_FIELDS, LABEL_FIELDS)
    if label not in OPERATOR_LABELS:
        raise ValueError(f"label must be one of {OPERATOR_LABELS}, got {label!r}")

    def part_exists(c: sqlite3.Connection) -> None:
        if c.execute("SELECT 1 FROM parts WHERE part_id = ?", (part_id,)).fetchone() is None:
            raise ValueError(f"no part with part_id {part_id!r} in the ledger")

    return _append(conn, "labels", row, check=part_exists)


def current_label(conn: sqlite3.Connection, part_id: str) -> str | None:
    """The most recent label for a part, or None if it was never labelled."""
    row = conn.execute(
        "SELECT label FROM labels WHERE part_id = ? ORDER BY seq DESC LIMIT 1", (part_id,)
    ).fetchone()
    return row[0] if row else None


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    rows_checked: int  # rows verified across all chains before any break
    table: str | None = None
    bad_part_id: str | None = None
    bad_seq: int | None = None
    reason: str | None = None

    def __bool__(self) -> bool:
        return self.ok


def _verify_table(conn: sqlite3.Connection, table: str, columns: tuple[str, ...] | None = None,
                  id_col: str = "part_id") -> tuple[int, ChainReport | None]:
    columns = columns or CHAINS[table]
    cols = ("seq", *columns, "prev_hash", "row_hash")
    cur = conn.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY seq")
    expected_prev = GENESIS
    checked = 0
    for values in cur:
        row = dict(zip(cols, values))

        def fail(reason: str) -> tuple[int, ChainReport]:
            return checked, ChainReport(
                False, checked, table, row[id_col], row["seq"], reason
            )

        if row["prev_hash"] != expected_prev:
            return fail(
                f"prev_hash link broken: stored {row['prev_hash'][:12]}..., "
                f"expected {expected_prev[:12]}... (row before it was edited, "
                f"deleted or inserted)"
            )
        recomputed = compute_row_hash(row, row["prev_hash"], columns)
        if recomputed != row["row_hash"]:
            return fail(
                f"row_hash mismatch: stored {row['row_hash'][:12]}..., "
                f"recomputed {recomputed[:12]}... (row contents were edited)"
            )
        expected_prev = row["row_hash"]
        checked += 1
    return checked, None


def verify_chain(conn: sqlite3.Connection) -> ChainReport:
    """Verify the `parts` chain, then the `labels` chain.

    Stops at the first broken row and reports its table, row and why.
    """
    total = 0
    for table in CHAINS:
        checked, failure = _verify_table(conn, table)
        if failure is not None:
            return ChainReport(
                False, total + checked, failure.table, failure.bad_part_id,
                failure.bad_seq, failure.reason,
            )
        total += checked
    return ChainReport(True, total)
