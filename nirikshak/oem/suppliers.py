"""Four simulated suppliers for the OEM portal, each with its own ledger file and hash chain.

    python -m nirikshak.oem.suppliers [--fresh]      # builds outputs/suppliers/ (or NIRIKSHAK_SUPPLIERS_DIR)

Each supplier is one run of the existing shift simulator (nirikshak/simulate/shift.py) with its own seed,
lots and scenario, written to suppliers_dir()/<key>/ledger.db; the drift engine then runs on it:

  A  Lot 47 drift case: vibration rises (fixture clamp wear), thread damage   (default SimConfig, seed 47)
  B  temperature drift in L14, mostly thread damage
  C  clean shift, no drift
  D  motor-current drift in L63, mostly head / neck scratches

For each supplier with a drift alert, a simulated OEM complaint is investigated (template narrative, no LLM)
and the 8D is signed by SIGNER, which adds that 8D to the knowledge base (kb.db, marked synthetic).
All of this is simulated data: names say "(simulated)" everywhere.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path

from nirikshak import data_source as ds
from nirikshak.drift import engine
from nirikshak.ledger import connect, verify_chain
from nirikshak.oem import kb
from nirikshak.simulate.shift import SimConfig, simulate_shift

SIGNER = "Demo QE (simulated)"
SEED_SOURCE = "seed: simulated supplier 8D"


@dataclass(frozen=True)
class Supplier:
    key: str
    name: str
    scenario: str
    sim: dict = field(default_factory=dict)       # SimConfig overrides
    complaint: str | None = None                  # simulated OEM complaint (None: nothing to complain about)

    def config(self) -> SimConfig:
        return SimConfig(**self.sim)


SUPPLIERS: tuple[Supplier, ...] = (
    Supplier("a", "Demo supplier A (simulated)", "Vibration drift (fixture clamp wear) in L47",
             {}, "Lot 47: 3 screws with damaged threads"),
    Supplier("b", "Demo supplier B (simulated)", "Temperature drift in L14",
             dict(seed=12, lots=("L12", "L13", "L14", "L15"), drift_lot="L14", drift_signal="temp_c",
                  start="2026-11-27T06:30:00",
                  defect_mix={"thread_top": 0.5, "thread_side": 0.3, "scratch_neck": 0.1, "manipulated_front": 0.1}),
             "Lot 14: 4 screws with damaged threads"),
    Supplier("c", "Demo supplier C (simulated)", "Clean shift, no drift",
             dict(seed=30, lots=("L30", "L31", "L32", "L33"), drift_lot=None, start="2026-11-28T14:30:00")),
    Supplier("d", "Demo supplier D (simulated)", "Motor-current drift in L63",
             dict(seed=61, lots=("L61", "L62", "L63", "L64"), drift_lot="L63", drift_signal="current_a",
                  start="2026-11-29T06:30:00",
                  defect_mix={"scratch_head": 0.6, "scratch_neck": 0.2, "manipulated_front": 0.1, "thread_side": 0.1}),
             "Lot 63: 2 screws with scratched heads"),
)
BY_KEY = {s.key: s for s in SUPPLIERS}
_build_lock = threading.Lock()


def suppliers_dir() -> Path:
    """NIRIKSHAK_SUPPLIERS_DIR, else a 'suppliers' folder next to the dashboard's own ledger."""
    env = os.environ.get("NIRIKSHAK_SUPPLIERS_DIR")
    return Path(env) if env else ds.main_db_path().parent / "suppliers"


def ledger_path(s: Supplier | str) -> Path:
    key = s if isinstance(s, str) else s.key
    return suppliers_dir() / key / "ledger.db"


def _seeded_suppliers() -> set[str]:
    conn = kb.open_kb()
    try:
        return {r[0] for r in conn.execute("SELECT supplier FROM kb WHERE source = ?", (SEED_SOURCE,))}
    finally:
        conn.close()


def is_built() -> bool:
    if not kb.kb_path().exists():
        return False
    if {s.name for s in SUPPLIERS if s.complaint} - _seeded_suppliers():
        return False
    for s in SUPPLIERS:
        p = ledger_path(s)
        if not p.exists():
            return False
        conn = connect(p)
        try:
            if conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 0:
                return False
        finally:
            conn.close()
    return True


def _simulate_to(path: Path, cfg: SimConfig) -> None:
    """Simulate in memory, then copy to disk in one go (sqlite backup: same rows, same hashes; ~20x faster
    than one fsync'd transaction per part)."""
    mem = connect(":memory:")
    try:
        simulate_shift(mem, cfg)
        disk = sqlite3.connect(str(path))
        try:
            mem.backup(disk)
        finally:
            disk.close()
    finally:
        mem.close()


def build(fresh: bool = True) -> list[dict]:
    """Simulate every supplier, run the drift engine, sign one 8D per drift supplier; seed the KB.

    fresh=False keeps what is there (KB rows, including 8Ds signed in the app, are never deleted) and
    only adds what is missing: an empty ledger is simulated, a drift supplier without a signed 8D gets
    one, and a signed seed 8D that is not in the KB yet is added to it.
    """
    root = suppliers_dir()
    if fresh and root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    kb.open_kb().close()                        # past-8D archive first: KB-0001..
    seeded = _seeded_suppliers()
    out = []
    for s in SUPPLIERS:
        path = ledger_path(s)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = connect(path)
        empty = conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 0
        conn.close()
        if empty:
            path.unlink()
            _simulate_to(path, s.config())
        conn = connect(path)
        try:
            res = engine.run(conn)
            v = verify_chain(conn)
        finally:
            conn.close()
        info = {"supplier": s.name, "ledger": str(path), "alerts": len(res.alerts), "chain_ok": v.ok,
                "rows_checked": v.rows_checked, "report": None}
        if res.alerts and s.complaint:
            with ds.using_db(path, supplier=s.name):
                signed = _signed_report(path)
                if signed is None:
                    inv = ds.investigate(s.complaint)
                    if inv.report_id is None:
                        raise RuntimeError(f"{s.name}: no 8D for {s.complaint!r}: {inv.note}")
                    ds.sign_report(inv.report_id, SIGNER, synthetic=True, source=SEED_SOURCE)
                    info["report"] = inv.report["report_id"]
                elif s.name not in seeded:     # KB was reset but the ledger still has the signed 8D
                    r = ds.get_report(signed)
                    kb.add_signed_report(r, s.name, synthetic=True, source=SEED_SOURCE)
                    info["report"] = r["report"]["report_id"]
        out.append(info)
    return out


def _signed_report(path: Path) -> int | None:
    conn = connect(path)
    try:
        row = conn.execute("SELECT report_id FROM reports_8d WHERE signed_by IS NOT NULL "
                           "ORDER BY report_id LIMIT 1").fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def ensure_built() -> None:
    """Add whatever is missing (first visit to an OEM page). Never deletes anything."""
    if is_built():
        return
    with _build_lock:
        if not is_built():
            build(fresh=False)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fresh", action="store_true", help="delete the suppliers folder first")
    args = ap.parse_args()
    for i in build(fresh=args.fresh):
        print(f"{i['supplier']}: {i['ledger']}  alerts={i['alerts']}  chain_ok={i['chain_ok']} "
              f"({i['rows_checked']} rows)  signed 8D={i['report'] or '-'}")
    conn = kb.open_kb()
    try:
        es = kb.entries(conn)
        print(f"kb: {kb.kb_path()}  {len(es)} entries, chain {kb.verify_kb(conn)}")
        for p in kb.patterns(es):
            print(f"  {p['label']}: {kb.seen_text(p)}; root cause {p['root_cause_category']!r}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
