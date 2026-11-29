"""Failure-pattern knowledge base: append-only, hash-chained `kb` table of signed 8Ds, and patterns.

One database for the OEM portal (suppliers_dir()/kb.db), shared by all suppliers. Each signed 8D adds
one row (data_source.sign_report -> add_signed_report): supplier, lot, 8D reference, leading signal,
defect types, root-cause category, corrective action, date. Rows are never updated; the table is
hash-chained with the same rule as the ledger's `parts` and `labels`:

    row_hash = sha256( canonical_json(KB_FIELDS) + prev_hash ),  "GENESIS" for the first row.

Seeds (all marked synthetic): the 4 past 8Ds in nirikshak/agents/kb/past_8d/ (supplier ARCHIVE) and
one signed 8D per simulated supplier with a drift (nirikshak/oem/suppliers.build).

Pattern matching is plain Python, no LLM: entries are grouped by (leading signal, defect type), where
the defect type is normalised to a family (FAMILIES) so MVTec classes (thread_side) and past-8D text
("crack / thread damage") meet. A pattern counts its cases (distinct supplier + lot), the suppliers it
was seen at, and its most common root-cause category and corrective action.
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from nirikshak.ledger.hashchain import ChainReport, _append, _verify_table

ARCHIVE = "Past 8D archive (synthetic)"

KB_FIELDS: tuple[str, ...] = (
    "entry_id", "ts", "supplier", "lot_id", "report_ref", "leading_signal", "defect_types",
    "defect_family", "root_cause_category", "corrective_action", "date", "synthetic", "source",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS kb (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id            TEXT NOT NULL UNIQUE,
    ts                  TEXT NOT NULL,
    supplier            TEXT NOT NULL,
    lot_id              TEXT,
    report_ref          TEXT NOT NULL,
    leading_signal      TEXT NOT NULL,
    defect_types        TEXT NOT NULL,
    defect_family       TEXT NOT NULL,
    root_cause_category TEXT NOT NULL,
    corrective_action   TEXT NOT NULL,
    date                TEXT NOT NULL,
    synthetic           INTEGER NOT NULL CHECK (synthetic IN (0, 1)),
    source              TEXT NOT NULL,
    prev_hash           TEXT NOT NULL,
    row_hash            TEXT NOT NULL UNIQUE
);
"""

# Defect family -> defect types of the screw recipe (MVTec AD classes) in it. Order breaks ties.
FAMILIES: dict[str, tuple[str, ...]] = {
    "thread damage": ("thread_side", "thread_top"),
    "scratch / burr": ("scratch_head", "scratch_neck"),
    "deformation": ("manipulated_front",),
}
# Free-text defects (past 8D front matter) -> family, first keyword that matches.
_KEYWORDS = (("thread", "thread damage"), ("scratch", "scratch / burr"), ("burr", "scratch / burr"),
             ("deform", "deformation"), ("manipulated", "deformation"))

SIGNAL_NAMES = {"vib_rms": "Vibration", "temp_c": "Temperature", "current_a": "Motor current",
                "none": "No sensor"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- families ---------------------------------------------------------------------------

def family_of_type(t: str) -> str:
    for fam, types in FAMILIES.items():
        if t in types:
            return fam
    return family_of_text(t)


def family_of_text(text: str) -> str:
    low = text.lower()
    return next((fam for kw, fam in _KEYWORDS if kw in low), low.strip() or "unknown")


def family_of(counts: dict[str, int]) -> str:
    """Family with the most confirmed defects (counts summed per family); ties -> FAMILIES order."""
    if not counts:
        return "unknown"
    tot: Counter = Counter()
    for t, n in counts.items():
        tot[family_of_type(t)] += n
    order = list(FAMILIES)
    return max(tot, key=lambda f: (tot[f], -order.index(f) if f in order else -len(order)))


# --- database ----------------------------------------------------------------------------

def connect(path: str | Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def append_entry(conn: sqlite3.Connection, **fields) -> str:
    """Append one KB row (entry_id and ts filled in) and return its row_hash."""
    unknown = set(fields) - set(KB_FIELDS)
    if unknown:
        raise ValueError(f"unknown kb fields: {sorted(unknown)}")
    row = {k: fields.get(k) for k in KB_FIELDS}
    row["ts"] = row["ts"] or _now()
    row["synthetic"] = int(bool(row["synthetic"]))
    missing = [k for k in KB_FIELDS if k not in ("lot_id", "entry_id") and row[k] in (None, "")]
    if missing:
        raise ValueError(f"missing kb fields: {missing}")
    n = conn.execute("SELECT COUNT(*) FROM kb").fetchone()[0]
    row["entry_id"] = row["entry_id"] or f"KB-{n + 1:04d}"
    return _append(conn, "kb", row, columns=KB_FIELDS)


def verify_kb(conn: sqlite3.Connection) -> ChainReport:
    """Recompute every kb row hash and prev_hash link (same rule as verify_chain on the ledger)."""
    checked, failure = _verify_table(conn, "kb", KB_FIELDS, id_col="entry_id")
    return failure if failure is not None else ChainReport(True, checked)    # ChainReport is falsy when broken


def entries(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM kb ORDER BY seq")]


# --- seeding and signed 8Ds ----------------------------------------------------------------

def _d5_text(body: str) -> str:
    m = re.search(r"\*\*D5[^*]*:\*\*\s*(.+)", body)
    return m.group(1).strip() if m else ""


def seed_archive(conn: sqlite3.Connection) -> int:
    """Add the past 8Ds (synthetic) once. Returns how many were added."""
    from nirikshak.agents.tools import load_kb
    have = {r[0] for r in conn.execute("SELECT report_ref FROM kb WHERE supplier = ?", (ARCHIVE,))}
    added = 0
    for c in load_kb():
        if c["id"] in have:
            continue
        append_entry(conn, supplier=ARCHIVE, lot_id=None, report_ref=c["id"],
                     leading_signal=c.get("leading_signal") or "none", defect_types=c.get("defect", ""),
                     defect_family=family_of_text(c.get("defect", "")),
                     root_cause_category=c.get("root_cause_category") or "unknown",
                     corrective_action=_d5_text(c["body"]) or "-", date=c.get("date") or "unknown",
                     synthetic=True, source=f"past 8D archive ({c['file']})")
        added += 1
    return added


def kb_path() -> Path:
    from nirikshak.oem.suppliers import suppliers_dir
    return suppliers_dir() / "kb.db"


def open_kb(path: str | Path | None = None) -> sqlite3.Connection:
    """The OEM knowledge base, with the past-8D archive seeded if it is not there yet."""
    conn = connect(path or kb_path())
    seed_archive(conn)
    return conn


def add_signed_report(r: dict, supplier: str, synthetic: bool = False, source: str = "signed in the dashboard",
                      path: str | Path | None = None) -> str:
    """KB entry for one signed 8D (row from data_source.get_report). Facts come from the 8D's evidence and
    the ledger it was built on (defect types of the confirmed rejects in the drift window)."""
    from nirikshak import data_source as ds
    rep = r["report"]
    lot = rep["evidence"]["lot_id"]
    s = ds.alert_summary(lot)
    types = (s or {}).get("defect_types") or {}
    d4 = rep["D4_root_cause"]
    sig = rep["evidence"]["drift_window"].get("leading_signal") or d4.get("leading_signal") or "none"
    from nirikshak.report.signal_templates import template_for
    conn = open_kb(path)
    try:
        return append_entry(
            conn, supplier=supplier, lot_id=lot, report_ref=rep["report_id"], leading_signal=sig,
            defect_types=", ".join(f"{t} x{n}" for t, n in types.items()) or "none confirmed",
            defect_family=family_of(types),
            root_cause_category=d4.get("root_cause_category") or template_for(sig)["root_cause_category"],
            corrective_action=(rep["D5_corrective_action"]["actions"] or [{"action": "-"}])[0]["action"],
            date=(r.get("signed_at") or _now())[:10], synthetic=synthetic, source=source)
    finally:
        conn.close()


# --- patterns (plain Python) --------------------------------------------------------------

def _case(e: dict) -> tuple[str, str]:
    return e["supplier"], e["lot_id"] or e["report_ref"]


def _most_common(es: list[dict], key: str) -> tuple[str, int]:
    """Most frequent value; ties -> the value of the latest entry."""
    c = Counter(e[key] for e in es)
    top = max(c.values())
    latest = max((e for e in es if c[e[key]] == top), key=lambda e: (e["date"], e["seq"]))
    return latest[key], top


def pattern_id(signal: str, family: str) -> str:
    return f"{signal}|{family}"


def pattern_label(signal: str, family: str) -> str:
    return f"{SIGNAL_NAMES.get(signal, signal)} + {family}"


def patterns(es: list[dict]) -> list[dict]:
    """Group entries by (leading signal, defect family), most cases first."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for e in es:
        groups.setdefault((e["leading_signal"], e["defect_family"]), []).append(e)
    out = []
    for (sig, fam), g in groups.items():
        cases = list(dict.fromkeys(_case(e) for e in g))
        suppliers = sorted({e["supplier"] for e in g if e["supplier"] != ARCHIVE})
        rc, rc_n = _most_common(g, "root_cause_category")
        fix, fix_n = _most_common(g, "corrective_action")
        out.append({
            "id": pattern_id(sig, fam), "label": pattern_label(sig, fam), "leading_signal": sig,
            "defect_family": fam, "n_entries": len(g), "n_cases": len(cases),
            "suppliers": suppliers, "n_suppliers": len(suppliers),
            "in_archive": any(e["supplier"] == ARCHIVE for e in g),
            "root_cause_category": rc, "root_cause_n": rc_n, "corrective_action": fix, "fix_n": fix_n,
            "first_date": min(e["date"] for e in g), "last_date": max(e["date"] for e in g),
            "n_synthetic": sum(e["synthetic"] for e in g), "entries": g,
        })
    out.sort(key=lambda p: (-p["n_cases"], -p["n_suppliers"], p["label"]))
    return out


def match(signal: str | None, defect_counts: dict[str, int], es: list[dict]) -> dict | None:
    """The known pattern for a case with this leading signal and these confirmed defect types, or None."""
    pid = pattern_id(signal or "none", family_of(defect_counts))
    return next((p for p in patterns(es) if p["id"] == pid), None)


def seen_text(p: dict) -> str:
    """'seen 2 times across 1 supplier and the past 8D archive'."""
    times = f"{p['n_cases']} time{'s' if p['n_cases'] != 1 else ''}"
    sup = f"{p['n_suppliers']} supplier{'s' if p['n_suppliers'] != 1 else ''}"
    return f"seen {times} across {sup}" + (" and the past 8D archive" if p["in_archive"] else "")


def known_pattern(signal: str | None, defect_counts: dict[str, int], path: str | Path | None = None) -> dict | None:
    """match() against the KB on disk; None if there is no match or the KB cannot be read."""
    try:
        conn = open_kb(path)
        try:
            return match(signal, defect_counts, entries(conn))
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return None


def pattern_brief(p: dict) -> dict:
    """The part of a pattern that goes into an 8D / the agent prompt (no entry rows)."""
    return {"id": p["id"], "label": p["label"], "seen": seen_text(p), "n_cases": p["n_cases"],
            "n_suppliers": p["n_suppliers"], "root_cause_category": p["root_cause_category"],
            "corrective_action": p["corrective_action"]}
