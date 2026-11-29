"""Build streamlit_demo/: a self-contained folder for Streamlit Community Cloud (the hosted dashboard demo).

    python scripts/build_demo.py              # regenerates streamlit_demo/ from the repo
    python scripts/build_demo.py --size 512   # longest image side in the bundle (default 768)

What goes in (app.py at the root, so Streamlit Cloud's main file path is just "app.py"):
  * the dashboard code (app.py, views/, nirikshak/ without the training / export scripts),
    .streamlit/config.toml, static/ (self-hosted OFL fonts), bench/drift_seeds.csv;
  * demo/ledger.db: one simulated shift (default SimConfig, seed 47) + drift engine alerts,
    built fresh here with the repo's own simulate_shift() and engine.run(), chain verified;
  * demo/suppliers/: the four simulated supplier ledgers (Demo supplier A-D) and the failure-pattern
    knowledge base (kb.db), built with nirikshak.oem.suppliers.build(), every chain verified;
  * only the MVTec AD screw test images and PatchCore heatmaps that these ledgers' rows
    point to, resized (same relative paths as in the ledger, so no ledger row changes);
  * README.md (attribution, licence), slim requirements.txt, .gitignore.

No secrets or env vars are needed: app.py sees demo/ledger.db and defaults to NIRIKSHAK_DEMO_REPLAY=1
and NIRIKSHAK_DB=demo/ledger.db (no model, no torch, no Ollama, no LLM calls).

The folder is its own git repo (pushed to the demo GitHub repo); a rebuild keeps .git/ and replaces
everything else. Needs the repo's data/ (MVTec AD) and outputs/screw/ (heatmaps from infer.py).
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MARKER = ".built_by_build_demo"
KEEP = {MARKER, ".git"}
SKIP_INSPECT = {"train.py", "infer.py", "evaluate.py", "export_int8.py", "download_data.py", "teach.py"}
CODE = ["app.py", "views", "nirikshak", ".streamlit/config.toml", "static", "bench/drift_seeds.csv"]
DB_REL = "demo/ledger.db"

# Pinned to the versions the dashboard is developed and tested with (no torch / anomalib / CUDA / ollama).
REQUIREMENTS = """\
# Hosted dashboard demo only: reads a pre-built ledger with precomputed scores; no model, no LLM.
streamlit==1.67.0
altair==6.3.0
numpy==2.4.6
pandas==3.1.1
matplotlib==3.11.2
reportlab==5.1.2
jsonschema==4.26.0
pillow==13.0.0
"""

GITIGNORE = f"""\
__pycache__/
*.pyc
{MARKER}
# written at runtime by Investigate (8D PDF + drift chart next to the ledger)
demo/8D_*
# 8D PDFs / charts of the simulated suppliers' signed 8Ds (the OEM pages do not use them)
demo/suppliers/*/8D_*
"""


def readme(stats: dict) -> str:
    return f"""\
# Nirikshak: AI quality engineer for auto-component MSMEs (hosted demo)

Hackathon prototype (BUILD 2036, TiE Global Summit 2026). On the shop floor Nirikshak runs fully offline: it
inspects every part with an anomaly model, keeps a hash-chained evidence ledger, warns when the process drifts
before rejects start, and drafts an evidence-backed 8D report for an OEM complaint with a local LLM (Gemma via
Ollama).

**This is a replay demo for Streamlit Community Cloud.** It has no anomaly model and no LLM:

- The ledger (`{DB_REL}`) is one simulated shift, built in advance: {stats['parts']} parts in lots
  {stats['lots']}, {stats['labels']} operator labels, {stats['alerts']} drift alert(s). Each part replays a real
  PatchCore result (score, image hash, heatmap) on an MVTec AD screw test image. Sensor readings and the drift
  scenario are synthetic. The ledger, the drift engine and `verify_chain()` run for real in the app.
- Replay mode switches on by itself: when `demo/ledger.db` is present, `app.py` defaults to
  `NIRIKSHAK_DEMO_REPLAY=1` and `NIRIKSHAK_DB=demo/ledger.db` (no secrets needed). No Gemma / LLM call is made.
  **Investigate** uses the recorded Gemma run only for sections that pass the current guards against this
  ledger, otherwise the sample 8D template text. All facts in the 8D (lot, drift window, times, part IDs,
  counts, chart, heatmaps) are computed from the ledger by Python. The page and the PDF say which narrative
  was used.
- Images are resized copies (longest side {stats['size']} px) of the {stats['images']} test images and
  {stats['heatmaps']} heatmaps this shift uses. `image_sha256` in the ledger is the hash of the original file.
- Complaints, 8D drafts and sign-offs made in the hosted app are written to its local disk, are shared by
  everyone using the same running app, and are lost when it restarts.

- `demo/suppliers/` holds four simulated suppliers ("Demo supplier A–D (simulated)"), each a run of the same
  shift simulator with its own seed and drift scenario in its own ledger file ({stats['supplier_line']}), and the
  failure-pattern knowledge base ({stats['kb_entries']} entries, all synthetic seeds: the 4 fictional past 8Ds and
  one template 8D per drifting supplier, signed by "Demo QE (simulated)").

Pages: Supplier section: Overview · Live inspection · Drift & sensors · Complaints & 8D · Evidence ledger.
OEM section: OEM view (suppliers, lots, quality passports with JSON / PDF export and verification) · Failure patterns.

## Run

Streamlit Community Cloud: main file path `app.py`; Python 3.11 (Advanced settings; the app is tested on 3.11).

Locally:

```bash
pip install -r requirements.txt
streamlit run app.py
```

This folder is generated by `scripts/build_demo.py` in the main project repository
(<https://github.com/krishnaswamykv2/nirikshak>); measured results and the full offline setup are there.
Do not edit it by hand.

## Data licence and attribution

The images are from the **MVTec AD** dataset (screw category), © MVTec Software GmbH,
<https://www.mvtec.com/company/research/datasets/mvtec-ad>, licensed under
**Creative Commons Attribution-NonCommercial-ShareAlike 4.0** (CC BY-NC-SA 4.0,
<https://creativecommons.org/licenses/by-nc-sa/4.0/>). The bundled copies are resized; the anomaly scores and
heatmaps are derived from it. This demo is **non-commercial** and, as required by ShareAlike, the bundled
images (`data/`) and derived heatmaps (`outputs/`) are shared under the same licence.

Paul Bergmann, Michael Fauser, David Sattlegger, Carsten Steger. "MVTec AD — A Comprehensive Real-World Dataset
for Unsupervised Anomaly Detection". IEEE/CVF CVPR 2019.

Fonts (`static/fonts/`): Archivo and IBM Plex Sans / Mono, SIL Open Font License 1.1 (licence texts included).
The past 8D reports in `nirikshak/agents/kb/past_8d/` are synthetic.
"""


def _copy_code(out: Path) -> None:
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pdf")
    for rel in CODE:
        src, dst = ROOT / rel, out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, ignore=ign)
        else:
            shutil.copy2(src, dst)
    for name in SKIP_INSPECT:
        (out / "nirikshak" / "inspect" / name).unlink(missing_ok=True)


def _build_ledger(db: Path) -> dict:
    from nirikshak.drift import engine
    from nirikshak.ledger import connect, verify_chain
    from nirikshak.simulate.shift import simulate_shift

    db.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db)
    try:
        simulate_shift(conn)
        engine.run(conn)
        v = verify_chain(conn)
        if not v.ok:
            raise SystemExit(f"verify_chain failed on the new ledger: {v}")
        q = lambda sql: conn.execute(sql).fetchone()[0]
        stats = {"parts": q("SELECT COUNT(*) FROM parts"), "labels": q("SELECT COUNT(*) FROM labels"),
                 "alerts": q("SELECT COUNT(*) FROM alerts"), "rows_checked": v.rows_checked,
                 "lots": ", ".join(r[0] for r in conn.execute("SELECT DISTINCT lot_id FROM parts ORDER BY lot_id"))}
    finally:
        conn.close()
    _compact(db)
    return stats


def _compact(db: Path) -> None:
    """One self-contained file (no -wal / -shm next to it)."""
    c = sqlite3.connect(db)
    c.execute("PRAGMA journal_mode=DELETE")
    c.execute("VACUUM")
    c.close()


def _build_suppliers(out: Path) -> dict:
    """Four simulated supplier ledgers + KB in demo/suppliers (the app finds them next to demo/ledger.db)."""
    import os
    from nirikshak.ledger import connect, verify_chain
    from nirikshak.oem import kb, suppliers

    root = out / "demo" / "suppliers"
    old = {k: os.environ.get(k) for k in ("NIRIKSHAK_SUPPLIERS_DIR", "NIRIKSHAK_DB")}
    os.environ["NIRIKSHAK_SUPPLIERS_DIR"] = str(root)
    os.environ["NIRIKSHAK_DB"] = str(out / DB_REL)
    try:
        info = suppliers.build(fresh=True)
        conn = kb.open_kb()
        try:
            v = kb.verify_kb(conn)
            n_kb = len(kb.entries(conn))
        finally:
            conn.close()
        if not v.ok:
            raise SystemExit(f"KB chain failed: {v}")
        dbs = []
        for s in suppliers.SUPPLIERS:
            p = suppliers.ledger_path(s)
            c = connect(p)
            try:
                if not verify_chain(c).ok:
                    raise SystemExit(f"verify_chain failed on {p}")
            finally:
                c.close()
            dbs.append(p)
    finally:
        for k, val in old.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val
    for p in dbs + [root / "kb.db"]:
        _compact(p)
    for f in root.glob("*/8D_*"):       # signed seed 8Ds' PDF / chart (~9 MB each): the OEM pages do not use them
        f.unlink()
    line = "; ".join(f"{i['supplier'].replace(' (simulated)', '')}: {i['alerts']} alert(s)" for i in info)
    return {"supplier_dbs": dbs, "supplier_line": line, "kb_entries": n_kb}


def _bundle_images(dbs: list[Path], out: Path, size: int) -> tuple[int, int]:
    from PIL import Image

    imgs, heats = set(), set()
    for db in dbs:
        c = sqlite3.connect(db)
        imgs |= {r[0] for r in c.execute("SELECT DISTINCT image_path FROM parts WHERE image_path IS NOT NULL")}
        heats |= {r[0] for r in c.execute("SELECT DISTINCT heatmap_path FROM parts WHERE heatmap_path IS NOT NULL")}
        c.close()
    missing = [p for p in sorted(imgs | heats) if not (ROOT / p).exists()]
    if missing:
        raise SystemExit(f"{len(missing)} image(s) referenced by the ledger are not on this machine, "
                         f"e.g. {missing[0]}. Run the MVTec download and infer.py first.")
    for rel in sorted(imgs | heats):
        im = Image.open(ROOT / rel)
        im.thumbnail((size, size), Image.Resampling.LANCZOS)
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if rel in heats and im.mode == "RGB":      # colour overlay: a 256-colour palette keeps it small
            im = im.quantize(colors=256, method=Image.Quantize.MEDIANCUT)
        im.save(dst, optimize=True)
    return len(imgs), len(heats)


def _size_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file() and ".git" not in f.parts) / 1e6


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "streamlit_demo")
    ap.add_argument("--size", type=int, default=768, help="longest image side in px (default 768)")
    args = ap.parse_args()
    out = args.out.resolve()

    if out.exists() and any(p.name not in KEEP for p in out.iterdir()):
        if not (out / MARKER).exists():
            raise SystemExit(f"{out} is not empty and was not made by this script ({MARKER} missing); "
                             f"not deleting it.")
        # Empty it but keep the folder itself and its .git (a shell or server whose cwd is the folder
        # would block rmtree; the folder is its own git repo).
        for child in out.iterdir():
            if child.name not in KEEP:
                shutil.rmtree(child) if child.is_dir() else child.unlink()
    out.mkdir(parents=True, exist_ok=True)
    (out / MARKER).write_text("Generated by scripts/build_demo.py; rebuilt (deleted, except .git) on every run.\n")

    _copy_code(out)
    stats = _build_ledger(out / DB_REL)
    stats.update(_build_suppliers(out))
    n_img, n_heat = _bundle_images([out / DB_REL, *stats["supplier_dbs"]], out, args.size)
    stats.update(images=n_img, heatmaps=n_heat, size=args.size)

    (out / "README.md").write_text(readme(stats), encoding="utf-8")
    (out / "requirements.txt").write_text(REQUIREMENTS, encoding="utf-8")
    (out / ".gitignore").write_text(GITIGNORE, encoding="utf-8")

    print(f"streamlit_demo built at {out}")
    print(f"  ledger: {stats['parts']} parts, {stats['labels']} labels, {stats['alerts']} alert(s), "
          f"chain verified ({stats['rows_checked']} rows)")
    print(f"  suppliers: {stats['supplier_line']}; kb: {stats['kb_entries']} entries, chains verified")
    print(f"  images: {n_img} test images + {n_heat} heatmaps, longest side {args.size} px")
    for sub in ("data", "outputs", "demo", "static", "nirikshak"):
        if (out / sub).exists():
            print(f"  {sub + '/':<11} {_size_mb(out / sub):6.1f} MB")
    print(f"  total      {_size_mb(out):6.1f} MB")


if __name__ == "__main__":
    main()
