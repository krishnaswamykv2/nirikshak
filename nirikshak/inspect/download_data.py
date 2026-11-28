"""Prepare MVTec AD categories in data/MVTecAD and check them.

Anomalib 2.7's automatic MVTec download is disabled (broken upstream links,
anomalib issue #3892), so download the per-category archives manually from
https://www.mvtec.com/research-teaching/datasets/mvtec-ad and place
`screw.tar.xz` / `metal_nut.tar.xz` in data/MVTecAD/. This script extracts them.

Note: MVTec AD is licensed CC BY-NC-SA 4.0 (non-commercial).
"""

import sys
import tarfile
from pathlib import Path

DATA_ROOT = Path(__file__).resolve().parents[2] / "data" / "MVTecAD"
CATEGORIES = ["screw", "metal_nut"]


def extract_if_needed(cat: str) -> None:
    cat_dir = DATA_ROOT / cat
    if (cat_dir / "train" / "good").is_dir():
        return
    archive = DATA_ROOT / f"{cat}.tar.xz"
    if not archive.exists():
        sys.exit(f"Missing {archive}. Download it from the MVTec AD website first.")
    print(f"Extracting {archive.name} ...")
    with tarfile.open(archive, "r:xz") as tf:
        tf.extractall(DATA_ROOT, filter="data")  # 'data' filter blocks path traversal / links outside


def main() -> None:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    for cat in CATEGORIES:
        extract_if_needed(cat)
        cat_dir = DATA_ROOT / cat
        n_train = len(list((cat_dir / "train" / "good").glob("*.png")))
        n_test = len(list((cat_dir / "test").rglob("*.png")))
        n_masks = len(list((cat_dir / "ground_truth").rglob("*.png")))
        defect_types = sorted(p.name for p in (cat_dir / "test").iterdir() if p.is_dir())
        print(f"{cat}: train/good={n_train} test={n_test} masks={n_masks} test classes={defect_types}")


if __name__ == "__main__":
    main()
