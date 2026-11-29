"""Build hf_space/: a self-contained Hugging Face Space (Docker SDK, CPU basic) for the dashboard demo.

    python scripts/build_space.py              # regenerates hf_space/ from the repo
    python scripts/build_space.py --size 512   # longest image side in the bundle (default 768)

What goes in:
  * the dashboard code (app.py, views/, nirikshak/ without the training / export scripts),
    .streamlit/config.toml, static/ (self-hosted OFL fonts), bench/drift_seeds.csv;
  * demo/ledger.db: one simulated shift (default SimConfig, seed 47) + drift engine alerts,
    built fresh here with the repo's own simulate_shift() and engine.run(), chain verified;
  * only the MVTec AD screw test images and PatchCore heatmaps that this shift's ledger rows
    point to, resized (same relative paths as in the ledger, so no ledger row changes);
  * README.md (Space front-matter, attribution, licence), Dockerfile, slim requirements.txt.

The Space runs with NIRIKSHAK_DEMO_REPLAY=1: no model, no torch, no Ollama, no LLM calls.
Needs the repo's data/ (MVTec AD) and outputs/screw/ (heatmaps from infer.py) on this machine.
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MARKER = ".built_by_build_space"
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

DOCKERFILE = f"""\
# Hugging Face Space, Docker SDK (CPU basic). Streamlit dashboard in demo replay mode.
FROM python:3.11-slim

# Spaces run the container as user 1000; files must be owned by it (the app writes 8D drafts to demo/).
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \\
    PATH=/home/user/.local/bin:$PATH \\
    PYTHONUNBUFFERED=1 \\
    MPLBACKEND=Agg \\
    MPLCONFIGDIR=/tmp/matplotlib \\
    NIRIKSHAK_DEMO_REPLAY=1 \\
    NIRIKSHAK_DB=/home/user/app/{DB_REL}
WORKDIR $HOME/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt

COPY --chown=user . .

EXPOSE 7860
CMD ["streamlit", "run", "app.py", "--server.port=7860", "--server.address=0.0.0.0", "--server.headless=true"]
"""

GITATTRIBUTES = """\
*.png filter=lfs diff=lfs merge=lfs -text
*.db filter=lfs diff=lfs merge=lfs -text
*.ttf filter=lfs diff=lfs merge=lfs -text
"""

DOCKERIGNORE = f"""\
**/__pycache__
{MARKER}
"""


def readme(stats: dict) -> str:
    return f"""\
---
title: Nirikshak
emoji: 🔍
colorFrom: indigo
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
license: cc-by-nc-sa-4.0
short_description: AI quality engineer for MSME suppliers (replay demo)
---

# Nirikshak: AI quality engineer for auto-component MSMEs (hosted demo)

Hackathon prototype (BUILD 2036, TiE Global Summit 2026). On the shop floor Nirikshak runs fully offline: it
inspects every part with an anomaly model, keeps a hash-chained evidence ledger, warns when the process drifts
before rejects start, and drafts an evidence-backed 8D report for an OEM complaint with a local LLM (Gemma via
Ollama).

**This Space is a replay demo on free CPU hardware.** It has no anomaly model and no LLM:

- The ledger (`{DB_REL}`) is one simulated shift, built in advance: {stats['parts']} parts in lots
  {stats['lots']}, {stats['labels']} operator labels, {stats['alerts']} drift alert(s). Each part replays a real
  PatchCore result (score, image hash, heatmap) on an MVTec AD screw test image. Sensor readings and the drift
  scenario are synthetic. The ledger, the drift engine and `verify_chain()` run for real in this Space.
- `NIRIKSHAK_DEMO_REPLAY=1`: no Gemma / LLM call is made. **Investigate** uses the recorded Gemma run only for
  sections that pass the current guards against this ledger, otherwise the sample 8D template text. All facts
  in the 8D (lot, drift window, times, part IDs, counts, chart, heatmaps) are computed from the ledger by
  Python. The page and the PDF say which narrative was used.
- Images are resized copies (longest side {stats['size']} px) of the {stats['images']} test images and
  {stats['heatmaps']} heatmaps this shift uses. `image_sha256` in the ledger is the hash of the original file.
- Complaints, 8D drafts and sign-offs you make here are written to the Space's local disk, are visible to other
  visitors of the same running Space, and are lost when it restarts.

Pages: Overview · Live inspection · Drift & sensors · Complaints & 8D · Evidence ledger.

Built by `scripts/build_space.py` in the project repository; measured results and the full offline setup are in
the repository README.

## Data licence and attribution

The images are from the **MVTec AD** dataset (screw category), © MVTec Software GmbH,
<https://www.mvtec.com/company/research/datasets/mvtec-ad>, licensed under
**Creative Commons Attribution-NonCommercial-ShareAlike 4.0** (CC BY-NC-SA 4.0,
<https://creativecommons.org/licenses/by-nc-sa/4.0/>). The bundled copies are resized; the anomaly scores and
heatmaps are derived from it. This demo is **non-commercial** and, as required by ShareAlike, the bundled
images and derived heatmaps are shared under the same licence.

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
    # One self-contained file (no -wal / -shm next to it).
    c = sqlite3.connect(db)
    c.execute("PRAGMA journal_mode=DELETE")
    c.execute("VACUUM")
    c.close()
    return stats


def _bundle_images(db: Path, out: Path, size: int) -> tuple[int, int]:
    from PIL import Image

    c = sqlite3.connect(db)
    imgs = {r[0] for r in c.execute("SELECT DISTINCT image_path FROM parts WHERE image_path IS NOT NULL")}
    heats = {r[0] for r in c.execute("SELECT DISTINCT heatmap_path FROM parts WHERE heatmap_path IS NOT NULL")}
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
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1e6


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "hf_space")
    ap.add_argument("--size", type=int, default=768, help="longest image side in px (default 768)")
    args = ap.parse_args()
    out = args.out.resolve()

    if out.exists() and any(out.iterdir()):
        if not (out / MARKER).exists():
            raise SystemExit(f"{out} is not empty and was not made by this script ({MARKER} missing); "
                             f"not deleting it.")
        # Empty it but keep the folder itself (a shell or server whose cwd is hf_space/ would block rmtree).
        for child in out.iterdir():
            if child.name != MARKER:
                shutil.rmtree(child) if child.is_dir() else child.unlink()
    out.mkdir(parents=True, exist_ok=True)
    (out / MARKER).write_text("Generated by scripts/build_space.py; rebuilt (deleted) on every run.\n")

    _copy_code(out)
    stats = _build_ledger(out / DB_REL)
    n_img, n_heat = _bundle_images(out / DB_REL, out, args.size)
    stats.update(images=n_img, heatmaps=n_heat, size=args.size)

    (out / "README.md").write_text(readme(stats), encoding="utf-8")
    (out / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    (out / "requirements.txt").write_text(REQUIREMENTS, encoding="utf-8")
    (out / ".gitattributes").write_text(GITATTRIBUTES, encoding="utf-8")
    (out / ".dockerignore").write_text(DOCKERIGNORE, encoding="utf-8")

    print(f"hf_space built at {out}")
    print(f"  ledger: {stats['parts']} parts, {stats['labels']} labels, {stats['alerts']} alert(s), "
          f"chain verified ({stats['rows_checked']} rows)")
    print(f"  images: {n_img} test images + {n_heat} heatmaps, longest side {args.size} px")
    for sub in ("data", "outputs", "demo", "static", "nirikshak"):
        if (out / sub).exists():
            print(f"  {sub + '/':<11} {_size_mb(out / sub):6.1f} MB")
    print(f"  total      {_size_mb(out):6.1f} MB")


if __name__ == "__main__":
    main()
