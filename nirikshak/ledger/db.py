"""SQLite schema for the Quality Ledger (minimal version, see CLAUDE.md)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS parts (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    part_id        TEXT UNIQUE NOT NULL,
    lot_id         TEXT NOT NULL,
    recipe         TEXT NOT NULL,
    ts             TEXT NOT NULL,
    shift          TEXT NOT NULL,
    image_sha256   TEXT NOT NULL,
    score          REAL NOT NULL,
    verdict        TEXT NOT NULL CHECK (verdict IN ('PASS', 'REJECT')),
    heatmap_path   TEXT,
    vib_rms        REAL,
    current_a      REAL,
    temp_c         REAL,
    operator_label TEXT CHECK (operator_label IN ('real_defect', 'false_alarm') OR operator_label IS NULL),
    prev_hash      TEXT NOT NULL,
    row_hash       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    alert_id       TEXT PRIMARY KEY,
    ts             TEXT NOT NULL,
    lot_id         TEXT,
    window_start   TEXT,
    window_end     TEXT,
    leading_signal TEXT,
    description    TEXT
);
CREATE TABLE IF NOT EXISTS complaints (
    complaint_id TEXT PRIMARY KEY,
    ts           TEXT NOT NULL,
    text         TEXT NOT NULL,
    lot_id       TEXT,
    status       TEXT
);
CREATE TABLE IF NOT EXISTS reports_8d (
    report_id    TEXT PRIMARY KEY,
    complaint_id TEXT,
    json         TEXT,
    pdf_path     TEXT,
    signed_by    TEXT,
    signed_at    TEXT
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open (and create if needed) a ledger database."""
    if str(db_path) != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()
