"""The single place the dashboard gets its data from.

Today every function is backed by the deterministic sample in
nirikshak/sample_data.py and the sample 8D JSON. To go live, replace the body of
each function (signatures and return shapes stay the same):

    load_parts      -> SELECT * FROM parts (nirikshak/ledger/db.py)
    load_drift      -> nirikshak/drift/engine.py
    verify_ledger   -> nirikshak/ledger/hashchain.verify_chain()
    investigate     -> nirikshak/agents/graph.py, then report.render_8d_pdf
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pandas as pd

from nirikshak import sample_data
from nirikshak.report.render import render_8d_pdf

ROOT = Path(__file__).resolve().parent.parent
OUTPUTS = ROOT / "outputs"
SAMPLE_8D = Path(__file__).parent / "report" / "samples" / "lot47_8d.json"

IS_SAMPLE = True                       # dashboard shows a "sample data" banner while True
THRESHOLD = sample_data.THRESHOLD


@lru_cache(maxsize=1)
def _ledger() -> pd.DataFrame:
    return sample_data.chain(sample_data.make_shift())


def load_parts(limit: int | None = None) -> pd.DataFrame:
    """Ledger rows in insertion order. `limit` = first N rows (replays a shift)."""
    df = _ledger()
    return (df if limit is None else df.iloc[:limit]).copy()


def load_drift(parts: pd.DataFrame, window: int = 20) -> pd.DataFrame:
    """Per-part rolling mean of PASS scores plus the drift limit and any alert."""
    out = parts[["part_id", "ts", "score", "verdict", "vib_rms"]].copy()
    passes = out["verdict"] == "PASS"
    out["rolling_pass_score"] = out["score"].where(passes).rolling(window, min_periods=window // 2).mean()
    out["vib_roll"] = out["vib_rms"].rolling(window, min_periods=window // 2).mean()
    return out


def drift_summary() -> dict:
    """Limits and alert times for the whole lot (from the drift engine)."""
    d = sample_data.drift_analysis(_ledger())
    return {k: v for k, v in d.items() if k not in ("rolling", "vib_roll")}


@dataclass
class VerifyResult:
    ok: bool
    rows_checked: int
    first_bad_part: str | None
    head_hash: str | None


def verify_ledger() -> VerifyResult:
    df = _ledger()
    ok, n, bad = sample_data.verify(df)
    return VerifyResult(ok, n, bad, df.iloc[-1]["row_hash"] if len(df) else None)


@dataclass
class Investigation:
    lot_id: str | None
    report: dict
    pdf_path: Path
    note: str


def parse_lot(text: str) -> str | None:
    m = re.search(r"\blot\s*[-#:]?\s*L?(\d+)", text, re.IGNORECASE)
    return f"L{int(m.group(1))}" if m else None


def investigate(complaint_text: str) -> Investigation:
    """Complaint text -> 8D report dict + rendered PDF. Sample: always returns Lot 47."""
    lot = parse_lot(complaint_text)
    report = json.loads(SAMPLE_8D.read_text())
    note = "Sample 8D loaded (agents not connected yet)."
    if lot and lot != report["complaint"]["lot_id"]:
        note += f" Complaint mentions {lot}; the sample only covers {report['complaint']['lot_id']}."
    pdf = render_8d_pdf(report, OUTPUTS / f"8D_{report['complaint']['lot_id']}.pdf", base_dir=SAMPLE_8D.parent)
    return Investigation(lot, report, pdf, note)
