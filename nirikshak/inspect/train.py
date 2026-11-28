"""Train an anomaly model (good parts only) on one MVTec AD category.

Usage:
    python -m nirikshak.inspect.train --category screw --model efficientad --max-steps 20000
    python -m nirikshak.inspect.train --category screw --model patchcore

The checkpoint is written under models/<Model>/MVTecAD/<category>/latest/weights/lightning/model.ckpt.
"""

import argparse
import time
from pathlib import Path

import torch
from anomalib.data import MVTecAD
from anomalib.engine import Engine
from anomalib.models import EfficientAd, Patchcore

REPO = Path(__file__).resolve().parents[2]
DATA_ROOT = REPO / "data" / "MVTecAD"
MODELS_DIR = REPO / "models"
IMAGENETTE_DIR = REPO / "data" / "imagenette"


def build(model_name: str, category: str, num_workers: int):
    if model_name == "efficientad":
        model = EfficientAd(imagenet_dir=IMAGENETTE_DIR)
        train_bs = 1  # required by EfficientAD
    elif model_name == "patchcore":
        model = Patchcore()
        train_bs = 32
    else:
        raise ValueError(model_name)
    dm = MVTecAD(
        root=DATA_ROOT,
        category=category,
        train_batch_size=train_bs,
        eval_batch_size=16,
        num_workers=num_workers,
    )
    return model, dm


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--category", default="screw")
    ap.add_argument("--model", default="efficientad", choices=["efficientad", "patchcore"])
    ap.add_argument("--max-steps", type=int, default=20000, help="EfficientAD only (PatchCore is 1 epoch)")
    ap.add_argument("--num-workers", type=int, default=4)
    args = ap.parse_args()

    if not torch.cuda.is_available():
        raise SystemExit("CUDA not available - refusing to train on CPU.")
    print(f"GPU: {torch.cuda.get_device_name(0)}")
    torch.set_float32_matmul_precision("high")

    model, dm = build(args.model, args.category, args.num_workers)
    if args.model == "efficientad":
        trainer_kw = {"max_steps": args.max_steps, "max_epochs": -1}
    else:
        trainer_kw = {"max_epochs": 1}

    engine = Engine(
        default_root_dir=MODELS_DIR,
        accelerator="gpu",
        devices=1,
        logger=False,
        **trainer_kw,
    )

    t0 = time.perf_counter()
    engine.fit(model=model, datamodule=dm)
    train_s = time.perf_counter() - t0
    print(f"Training time: {train_s:.1f} s")

    results = engine.test(model=model, datamodule=dm)
    print("Test metrics:", results)
    print("Checkpoint:", engine.trainer.checkpoint_callback.best_model_path or engine.best_model_path)


if __name__ == "__main__":
    main()
