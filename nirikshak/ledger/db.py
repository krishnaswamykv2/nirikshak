"""SQLite schema and connection helpers for the Quality Ledger.

Schema follows CLAUDE.md. `parts` and `labels` each have one extra column,
`seq`, an INTEGER PRIMARY KEY that fixes the order of that table's hash
chain. It is not part of the hashed content: the prev_hash links already make
reordering, insertion and deletion detectable.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

# Columns of `parts` that are covered by row_hash, in schema order.
PART_FIELDS: tuple[str, ...] = (
    "part_id",
    "lot_id",
    "recipe",
    "ts",
    "shift",
    "image_sha256",
    "image_path",
    "score",
    "verdict",
    "heatmap_path",
    "vib_rms",
    "current_a",
    "temp_c",
)

# Columns of `labels` that are covered by its row_hash.
LABEL_FIELDS: tuple[str, ...] = ("part_id", "ts", "label", "labelled_by")

VERDICTS = ("PASS", "REJECT")
SHIFTS = ("A", "B", "C")
OPERATOR_LABELS = ("real_defect", "false_alarm")

SCHEMA = """
CREATE TABLE IF NOT EXISTS parts (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    part_id        TEXT NOT NULL UNIQUE,
    lot_id         TEXT NOT NULL,
    recipe         TEXT NOT NULL,
    ts             TEXT NOT NULL,
    shift          TEXT NOT NULL CHECK (shift IN ('A', 'B', 'C')),
    image_sha256   TEXT NOT NULL,
    image_path     TEXT,
    score          REAL NOT NULL,
    verdict        TEXT NOT NULL CHECK (verdict IN ('PASS', 'REJECT')),
    heatmap_path   TEXT,
    vib_rms        REAL,
    current_a      REAL,
    temp_c         REAL,
    prev_hash      TEXT NOT NULL,
    row_hash       TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_parts_lot ON parts (lot_id);
CREATE INDEX IF NOT EXISTS idx_parts_ts  ON parts (ts);

-- Append-only operator labels, hash-chained separately from parts.
CREATE TABLE IF NOT EXISTS labels (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    part_id        TEXT NOT NULL REFERENCES parts (part_id),
    ts             TEXT NOT NULL,
    label          TEXT NOT NULL CHECK (label IN ('real_defect', 'false_alarm')),
    labelled_by    TEXT NOT NULL,
    prev_hash      TEXT NOT NULL,
    row_hash       TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_labels_part ON labels (part_id);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT NOT NULL,
    lot_id         TEXT,
    window_start   TEXT,
    window_end     TEXT,
    leading_signal TEXT,
    description    TEXT
);

CREATE TABLE IF NOT EXISTS complaints (
    complaint_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT NOT NULL,
    text           TEXT NOT NULL,
    lot_id         TEXT,
    status         TEXT NOT NULL DEFAULT 'open'
);

CREATE TABLE IF NOT EXISTS reports_8d (
    report_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    complaint_id   INTEGER REFERENCES complaints (complaint_id),
    json           TEXT NOT NULL,
    pdf_path       TEXT,
    signed_by      TEXT,
    signed_at      TEXT
);
"""


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    """Open the ledger database and make sure all tables exist.

    isolation_level=None puts sqlite3 in autocommit mode so append_part can
    manage its own BEGIN IMMEDIATE ... COMMIT transaction.
    """
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


ALERT_FIELDS: tuple[str, ...] = (
    "ts", "lot_id", "window_start", "window_end", "leading_signal", "description",
)


def append_alert(conn: sqlite3.Connection, **fields) -> int:
    """Insert one drift alert and return its integer alert_id.

    Alerts are derived from the ledger (they can be recomputed from `parts`),
    so they are not hash-chained. Unknown keys are rejected.
    """
    unknown = set(fields) - set(ALERT_FIELDS)
    if unknown:
        raise ValueError(f"unknown alert fields: {sorted(unknown)}")
    if not fields.get("ts"):
        raise ValueError("alert needs a ts")
    cur = conn.execute(
        f"INSERT INTO alerts ({', '.join(ALERT_FIELDS)}) VALUES ({', '.join('?' * len(ALERT_FIELDS))})",
        [fields.get(k) for k in ALERT_FIELDS],
    )
    return int(cur.lastrowid)
