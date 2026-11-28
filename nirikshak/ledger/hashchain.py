"""Hash chain for the `parts` table.

row_hash = SHA-256( canonical_json(fields) + prev_hash ), prev_hash of the first row is "GENESIS".
Rows are chained in insertion order (the `seq` column).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any, Mapping

GENESIS = "GENESIS"

PART_FIELDS = (
    "part_id", "lot_id", "recipe", "ts", "shift", "image_sha256", "score", "verdict",
    "heatmap_path", "vib_rms", "current_a", "temp_c", "operator_label",
)


def compute_row_hash(fields: Mapping[str, Any], prev_hash: str) -> str:
    payload = {k: fields.get(k) for k in PART_FIELDS}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256((canonical + prev_hash).encode("utf-8")).hexdigest()


def _last_hash(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT row_hash FROM parts ORDER BY seq DESC LIMIT 1").fetchone()
    return row[0] if row else GENESIS


def append_part(conn: sqlite3.Connection, part: Mapping[str, Any], commit: bool = True) -> str:
    """Append one inspected part to the ledger and return its row_hash."""
    missing = [k for k in ("part_id", "lot_id", "recipe", "ts", "shift", "image_sha256",
                           "score", "verdict") if part.get(k) is None]
    if missing:
        raise ValueError(f"part is missing required fields: {missing}")
    fields = {k: part.get(k) for k in PART_FIELDS}
    fields["score"] = float(fields["score"])
    for k in ("vib_rms", "current_a", "temp_c"):
        if fields[k] is not None:
            fields[k] = float(fields[k])
    prev_hash = _last_hash(conn)
    row_hash = compute_row_hash(fields, prev_hash)
    cols = list(PART_FIELDS) + ["prev_hash", "row_hash"]
    conn.execute(
        f"INSERT INTO parts ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
        [fields[k] for k in PART_FIELDS] + [prev_hash, row_hash],
    )
    if commit:
        conn.commit()
    return row_hash


def verify_chain(conn: sqlite3.Connection) -> tuple[bool, str | None]:
    """Recompute every hash. Returns (True, None) or (False, part_id of the first broken row)."""
    prev = GENESIS
    for row in conn.execute(f"SELECT {', '.join(PART_FIELDS)}, prev_hash, row_hash FROM parts ORDER BY seq"):
        fields = {k: row[k] for k in PART_FIELDS}
        if row["prev_hash"] != prev or compute_row_hash(fields, prev) != row["row_hash"]:
            return False, row["part_id"]
        prev = row["row_hash"]
    return True, None


def append_alert(conn: sqlite3.Connection, alert: Mapping[str, Any], commit: bool = True) -> str:
    """Insert a drift alert into the `alerts` table and return its alert_id."""
    cols = ("alert_id", "ts", "lot_id", "window_start", "window_end", "leading_signal", "description")
    conn.execute(
        f"INSERT INTO alerts ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
        [alert.get(k) for k in cols],
    )
    if commit:
        conn.commit()
    return alert["alert_id"]
