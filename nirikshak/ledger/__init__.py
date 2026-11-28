"""Quality Ledger: SQLite store with a SHA-256 hash chain over the `parts` table."""
from .db import connect, init_db
from .hashchain import append_part, append_alert, verify_chain, compute_row_hash, PART_FIELDS

__all__ = ["connect", "init_db", "append_part", "append_alert", "verify_chain",
           "compute_row_hash", "PART_FIELDS"]
