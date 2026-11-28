"""Quality Ledger: SQLite storage with a SHA-256 hash chain over inspected parts."""

from .db import PART_FIELDS, connect, init_db
from .hashchain import GENESIS, ChainReport, append_part, compute_row_hash, verify_chain

__all__ = [
    "GENESIS",
    "PART_FIELDS",
    "ChainReport",
    "append_part",
    "compute_row_hash",
    "connect",
    "init_db",
    "verify_chain",
]
