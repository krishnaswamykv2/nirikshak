"""Inspection recipes: per part type, the model, its reject threshold and measured error rates.

`build` reads the per-image results written by infer.py (outputs/<category>/scores.csv),
picks the F1-optimal reject threshold (verdict REJECT when score >= threshold; defective
is the positive class), and writes:

  nirikshak/inspect/recipes/<category>.json         the recipe (threshold + measured rates)
  nirikshak/inspect/recipes/<category>_scores.csv   per-image score snapshot + image SHA-256

The snapshot holds numbers and paths only (no images), so the shift simulator and the
tests run on real model scores without the git-ignored outputs/ or data/ folders.

Caveat: the threshold is chosen on the same MVTec test images it is measured on, so the
reported F1 / false-reject rate are optimistic for unseen parts.

Run:  python -m nirikshak.inspect.recipe --category screw --model patchcore --ckpt <path>
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
RECIPES_DIR = Path(__file__).resolve().parent / "recipes"


def f1_optimal_threshold(scores: list[float], labels: list[int]) -> dict:
    """Threshold t (REJECT if score >= t) maximising F1 for label 1 = defective.

    Candidates are the observed scores. Ties on F1 go to the lower false-reject rate.
    """
    n_pos = sum(labels)
    n_neg = len(labels) - n_pos
    best = None
    for t in sorted(set(scores)):
        tp = sum(1 for s, y in zip(scores, labels) if s >= t and y == 1)
        fp = sum(1 for s, y in zip(scores, labels) if s >= t and y == 0)
        fn = n_pos - tp
        f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
        key = (f1, -fp)
        if best is None or key > best[0]:
            best = (key, {"threshold": t, "f1": f1, "tp": tp, "fp": fp, "fn": fn,
                          "precision": tp / (tp + fp), "recall": tp / n_pos,
                          "false_reject_rate_good": fp / n_neg, "miss_rate_defective": fn / n_pos,
                          "n_good": n_neg, "n_defective": n_pos})
    return best[1]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(category: str, model: str, ckpt: str, scores_csv: Path) -> dict:
    from sklearn.metrics import roc_auc_score     # here, not at top: the dashboard / hosted demo has no sklearn
    rows = list(csv.DictReader(scores_csv.open()))
    scores = [float(r["score"]) for r in rows]
    labels = [int(r["true_label"]) for r in rows]
    best = f1_optimal_threshold(scores, labels)
    recipe = {
        "recipe": category,
        "model": model,
        "checkpoint": Path(ckpt).as_posix(),
        "threshold": best["threshold"],
        "threshold_rule": "F1-optimal on the MVTec AD test set; REJECT when score >= threshold",
        "metrics": {"image_auroc": roc_auc_score(labels, scores),
                    **{k: v for k, v in best.items() if k != "threshold"}},
        "scores_csv": f"nirikshak/inspect/recipes/{category}_scores.csv",
        "note": "Threshold tuned and measured on the same test images: rates are optimistic.",
    }
    RECIPES_DIR.mkdir(exist_ok=True)
    old = RECIPES_DIR / f"{category}.json"
    if old.exists():        # keep metrics measured by evaluate.py (pixel AUROC) across rebuilds
        prev = json.loads(old.read_text()).get("metrics", {})
        recipe["metrics"].update({k: v for k, v in prev.items() if k.startswith("pixel_")})
    snap = RECIPES_DIR / f"{category}_scores.csv"
    with snap.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["image_path", "defect_type", "score", "true_label",
                                          "heatmap_path", "image_sha256"])
        w.writeheader()
        for r in rows:
            w.writerow({"image_path": r["image_path"], "defect_type": r["defect_type"], "score": r["score"],
                        "true_label": r["true_label"], "heatmap_path": r["heatmap_path"],
                        "image_sha256": sha256_file(REPO / r["image_path"])})
    (RECIPES_DIR / f"{category}.json").write_text(json.dumps(recipe, indent=2) + "\n")
    return recipe


def load_recipe(category: str) -> dict:
    return json.loads((RECIPES_DIR / f"{category}.json").read_text())


def load_scores(category: str) -> list[dict]:
    """Per-image snapshot rows with score as float and true_label as int."""
    rows = list(csv.DictReader((RECIPES_DIR / f"{category}_scores.csv").open()))
    for r in rows:
        r["score"] = float(r["score"])
        r["true_label"] = int(r["true_label"])
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--category", default="screw")
    ap.add_argument("--model", default="patchcore")
    ap.add_argument("--ckpt", required=True)
    ap.add_argument("--scores", type=Path, default=None, help="default outputs/<category>/scores.csv")
    args = ap.parse_args()
    r = build(args.category, args.model, args.ckpt, args.scores or REPO / "outputs" / args.category / "scores.csv")
    m = r["metrics"]
    print(f"recipe {r['recipe']} ({r['model']}): threshold {r['threshold']:.4f} (F1-optimal)")
    print(f"  F1 {m['f1']:.4f}  precision {m['precision']:.4f}  recall {m['recall']:.4f}  AUROC {m['image_auroc']:.4f}")
    print(f"  false-reject rate on good parts: {m['fp']}/{m['n_good']} = {m['false_reject_rate_good']:.1%}")
    print(f"  missed defective parts:          {m['fn']}/{m['n_defective']} = {m['miss_rate_defective']:.1%}")


if __name__ == "__main__":
    main()
