"""Export a trained PatchCore checkpoint to OpenVINO IR, FP32 and INT8.

FP32: anomalib's to_openvino (pre- and post-processing are inside the graph), fixed input 1x3x256x256,
      float32 RGB in [0, 1].
INT8: NNCF post-training quantization of the FP32 IR. Calibration uses ONLY train/good images (a factory
      only has good parts at setup time), never the test set, so the test AUROC in bench/run.py stays clean.

Usage:
    python -m nirikshak.inspect.export_int8 --category screw
Writes models/openvino/<category>/fp32/model.xml|.bin and models/openvino/<category>/int8/model.xml|.bin.
"""

import argparse
import shutil
import time
from pathlib import Path

import numpy as np
import nncf
import openvino as ov
from anomalib.models import Patchcore

from nirikshak.inspect.train import DATA_ROOT, MODELS_DIR, REPO

INPUT_HW = (256, 256)  # PatchCore default pre-processor size; bench/run.py resizes to the same


def load_image(path: Path, hw: tuple[int, int] = INPUT_HW) -> np.ndarray:
    """Same preprocessing as bench/run.py: RGB, bilinear (antialiased) resize, [0,1], NCHW float32."""
    from PIL import Image

    img = Image.open(path).convert("RGB").resize((hw[1], hw[0]), Image.BILINEAR)
    arr = np.asarray(img, dtype=np.float32) / 255.0
    return arr.transpose(2, 0, 1)[None]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--category", default="screw")
    ap.add_argument("--ckpt", type=Path, default=None, help="default: from nirikshak/inspect/recipes/<category>.json")
    ap.add_argument("--calib-size", type=int, default=300, help="number of train/good images for INT8 calibration")
    args = ap.parse_args()

    if args.ckpt is None:
        import json

        recipe = json.loads((REPO / "nirikshak/inspect/recipes" / f"{args.category}.json").read_text())
        args.ckpt = REPO / recipe["checkpoint"]
    out = MODELS_DIR / "openvino" / args.category
    print("Checkpoint:", args.ckpt)

    # --- FP32 ---
    t0 = time.perf_counter()
    model = Patchcore.load_from_checkpoint(str(args.ckpt), map_location="cpu").eval().cpu()
    tmp = out / "_export"
    xml = model.to_openvino(tmp, input_size=INPUT_HW, compression_type=None)
    fp32_dir = out / "fp32"
    fp32_dir.mkdir(parents=True, exist_ok=True)
    ov_model = ov.Core().read_model(xml)
    ov.save_model(ov_model, fp32_dir / "model.xml", compress_to_fp16=False)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"FP32 IR: {fp32_dir / 'model.xml'} ({time.perf_counter() - t0:.1f} s)")
    print("  inputs :", [(i.get_any_name(), i.get_partial_shape()) for i in ov_model.inputs])
    print("  outputs:", [(o.get_any_name(), o.get_partial_shape()) for o in ov_model.outputs])

    # --- INT8 (PTQ, calibrated on train/good only) ---
    t0 = time.perf_counter()
    train_imgs = sorted((DATA_ROOT / args.category / "train" / "good").glob("*.png"))[: args.calib_size]
    calib = nncf.Dataset(train_imgs, lambda p: load_image(p))
    q_model = nncf.quantize(ov_model, calib, subset_size=len(train_imgs))
    int8_dir = out / "int8"
    int8_dir.mkdir(parents=True, exist_ok=True)
    ov.save_model(q_model, int8_dir / "model.xml", compress_to_fp16=False)
    print(f"INT8 IR: {int8_dir / 'model.xml'} ({time.perf_counter() - t0:.1f} s, {len(train_imgs)} calib images)")


if __name__ == "__main__":
    main()
