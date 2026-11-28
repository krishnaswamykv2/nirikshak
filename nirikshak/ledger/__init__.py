"""Quality Ledger: SQLite storage with SHA-256 hash chains over parts and labels."""

from .db import ALERT_FIELDS, LABEL_FIELDS, PART_FIELDS, append_alert, connect, init_db
from .hashchain import (
    GENESIS,
    ChainReport,
    append_label,
    append_part,
    compute_row_hash,
    current_label,
    verify_chain,
)

__all__ = [
    "ALERT_FIELDS",
    "GENESIS",
    "LABEL_FIELDS",
    "PART_FIELDS",
    "ChainReport",
    "append_alert",
    "append_label",
    "append_part",
    "compute_row_hash",
    "connect",
    "current_label",
    "init_db",
    "verify_chain",
]
