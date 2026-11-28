"""Measure test-set metrics with anomalib's evaluator and save pixel AUROC into the recipe.

Runs Engine.test (MVTec AD test split, ground-truth masks) on the recipe's checkpoint and
adds to nirikshak/inspect/recipes/<category>.json -> metrics:
    pixel_auroc, pixel_auroc_source, and the evaluator's image AUROC as a cross-check.

Usage:
    python -m nirikshak.inspect.evaluate --category screw
"""
from __future__ import annotations

import argparse
import json
from datetime import date

from anomalib.engine import Engine

from nirikshak.inspect.recipe import RECIPES_DIR, load_recipe
from nirikshak.inspect.train import MODELS_DIR, REPO, build


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--category", default="screw")
    ap.add_argument("--num-workers", type=int, default=4)
    args = ap.parse_args()

    recipe = load_recipe(args.category)
    model, dm = build(recipe["model"], args.category, args.num_workers)
    engine = Engine(default_root_dir=MODELS_DIR, accelerator="gpu", devices=1, logger=False)
    results = engine.test(model=model, datamodule=dm, ckpt_path=str(REPO / recipe["checkpoint"]))
    metrics = {k: float(v) for k, v in results[0].items()}
    print("anomalib test metrics:", metrics)
    if "pixel_AUROC" not in metrics:
        raise SystemExit("evaluator returned no pixel_AUROC; recipe not changed")

    recipe["metrics"]["pixel_auroc"] = metrics["pixel_AUROC"]
    recipe["metrics"]["pixel_auroc_source"] = (
        f"anomalib Engine.test on the MVTec AD {args.category} test split with ground-truth masks, "
        f"{date.today().isoformat()} (python -m nirikshak.inspect.evaluate); same run's image_AUROC "
        f"{metrics.get('image_AUROC', float('nan')):.4f}")
    path = RECIPES_DIR / f"{args.category}.json"
    path.write_text(json.dumps(recipe, indent=2) + "\n")
    print(f"pixel AUROC {metrics['pixel_AUROC']:.4f} -> {path.relative_to(REPO)}")


if __name__ == "__main__":
    main()
