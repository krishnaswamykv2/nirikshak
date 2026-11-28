"""Score every test image of a category with a trained checkpoint.

Writes to outputs/<category>/:
  - <defect_type>_<stem>.png : heatmap overlay (anomaly map on the original image)
  - scores.csv               : image_path, defect_type, score, true_label, pred_label
and prints image AUROC (computed with scikit-learn from scores.csv values).

Usage:
    python -m nirikshak.inspect.infer --category screw --model efficientad --ckpt <path>
"""

import argparse
import csv
from pathlib import Path

import cv2
import numpy as np
from anomalib.engine import Engine
from sklearn.metrics import roc_auc_score

from nirikshak.inspect.train import MODELS_DIR, REPO, build

OUT_ROOT = REPO / "outputs"


def heatmap_overlay(image_path: str, amap: np.ndarray) -> np.ndarray:
    """Overlay a [0,1] anomaly map on the original image (fixed scale, comparable across images)."""
    img = cv2.imread(image_path, cv2.IMREAD_COLOR)
    amap = cv2.resize(amap.astype(np.float32), (img.shape[1], img.shape[0]))
    amap_u8 = (np.clip(amap, 0.0, 1.0) * 255).astype(np.uint8)
    colored = cv2.applyColorMap(amap_u8, cv2.COLORMAP_JET)
    return cv2.addWeighted(img, 0.55, colored, 0.45, 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--category", default="screw")
    ap.add_argument("--model", default="efficientad", choices=["efficientad", "patchcore"])
    ap.add_argument("--ckpt", type=Path, required=True)
    ap.add_argument("--num-workers", type=int, default=4)
    args = ap.parse_args()

    model, dm = build(args.model, args.category, args.num_workers)
    engine = Engine(default_root_dir=MODELS_DIR, accelerator="gpu", devices=1, logger=False)
    batches = engine.predict(model=model, datamodule=dm, ckpt_path=args.ckpt, return_predictions=True)

    out_dir = OUT_ROOT / args.category
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for batch in batches:
        maps = batch.anomaly_map.squeeze(1) if batch.anomaly_map.ndim == 4 else batch.anomaly_map
        for i, path in enumerate(batch.image_path):
            p = Path(path)
            defect_type = p.parent.name
            heat_path = out_dir / f"{defect_type}_{p.stem}.png"
            cv2.imwrite(str(heat_path), heatmap_overlay(str(p), maps[i].cpu().numpy()))
            rows.append({
                "image_path": p.relative_to(REPO).as_posix(),
                "defect_type": defect_type,
                "score": float(batch.pred_score[i]),
                "true_label": int(batch.gt_label[i]),
                "pred_label": int(batch.pred_label[i]),
                "heatmap_path": heat_path.relative_to(REPO).as_posix(),
            })

    csv_path = out_dir / "scores.csv"
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    y = [r["true_label"] for r in rows]
    s = [r["score"] for r in rows]
    print(f"Wrote {len(rows)} heatmaps + {csv_path.relative_to(REPO)}")
    print(f"good={y.count(0)} defective={y.count(1)}")
    print(f"Image AUROC: {roc_auc_score(y, s):.4f}")


if __name__ == "__main__":
    main()
