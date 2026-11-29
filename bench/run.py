"""CPU benchmark of the OpenVINO PatchCore models (FP32 and INT8) on the MVTec AD test set.

Measures, per precision:
  - model size on disk (MB, .xml + .bin)
  - latency per image, mean and p95 (ms). Two numbers:
      infer_ms : OpenVINO inference only (preprocessed tensor in, outputs out)
      e2e_ms   : read PNG from disk + resize + inference (what one part costs at a station)
  - parts per minute = 60000 / mean e2e_ms (single image at a time, no batching)
  - image AUROC on the test set (pred_score vs good/defective folder label)

Deliberately light so it runs on a Raspberry Pi 4B: needs only openvino, numpy and Pillow
(no torch / anomalib / sklearn). AUROC is computed with a rank formula in numpy.

Usage:
    python bench/run.py                                  # all threads
    python bench/run.py --threads 4 --label "4-thread CPU, Pi-class constraint"
Appends rows to bench/results.csv (use --fresh to start a new file).
"""

import argparse
import csv
import datetime as dt
import os
import platform
import socket
import statistics
import time
from pathlib import Path

import numpy as np
import openvino as ov
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
INPUT_HW = (256, 256)
FIELDS = [
    "run_ts", "machine", "cpu", "os", "label", "threads_requested", "threads_used", "openvino",
    "precision", "model_mb", "n_images", "warmup",
    "infer_mean_ms", "infer_p95_ms", "e2e_mean_ms", "e2e_p95_ms", "parts_per_min", "image_auroc",
]


def load_image(path: Path, hw=INPUT_HW) -> np.ndarray:
    """RGB, bilinear (antialiased) resize, [0,1], NCHW float32. Same as nirikshak/inspect/export_int8.py."""
    img = Image.open(path).convert("RGB").resize((hw[1], hw[0]), Image.BILINEAR)
    return (np.asarray(img, dtype=np.float32) / 255.0).transpose(2, 0, 1)[None]


def auroc(scores: np.ndarray, labels: np.ndarray) -> float:
    """Image AUROC via the Mann-Whitney rank statistic (ties get average ranks)."""
    order = np.argsort(scores, kind="mergesort")
    s = scores[order]
    ranks = np.empty(len(s), dtype=np.float64)
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and s[j + 1] == s[i]:
            j += 1
        ranks[i : j + 1] = (i + j) / 2.0 + 1.0
        i = j + 1
    r = np.empty_like(ranks)
    r[order] = ranks
    pos = labels == 1
    n_pos, n_neg = int(pos.sum()), int((~pos).sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    return float((r[pos].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def p95(xs: list[float]) -> float:
    return float(np.percentile(np.asarray(xs), 95))


def cpu_name() -> str:
    name = platform.processor()
    if platform.system() == "Windows":
        try:
            import winreg

            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            name = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    try:  # Linux / Raspberry Pi
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.lower().startswith(("model name", "model\t", "hardware")):
                name = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    return name or platform.machine()


def test_set(root: Path) -> list[tuple[Path, int]]:
    items = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        for f in sorted(d.glob("*.png")):
            items.append((f, 0 if d.name == "good" else 1))
    return items


def bench_one(core: ov.Core, xml: Path, threads: int, items, warmup: int) -> dict:
    cfg = {"PERFORMANCE_HINT": "LATENCY"}
    if threads > 0:
        cfg["INFERENCE_NUM_THREADS"] = threads
    else:  # all logical CPUs; the LATENCY hint alone would pin to performance cores only
        cfg.update(INFERENCE_NUM_THREADS=os.cpu_count(), SCHEDULING_CORE_TYPE="ANY_CORE", ENABLE_HYPER_THREADING=True)
    compiled = core.compile_model(str(xml), "CPU", cfg)
    threads_used = int(compiled.get_property("INFERENCE_NUM_THREADS"))
    req = compiled.create_infer_request()
    score_out = compiled.output("pred_score")

    for path, _ in items[:warmup]:
        req.infer({0: load_image(path)})

    infer_ms, e2e_ms, scores, labels = [], [], [], []
    for path, label in items:
        t0 = time.perf_counter()
        x = load_image(path)
        t1 = time.perf_counter()
        res = req.infer({0: x})
        t2 = time.perf_counter()
        scores.append(float(np.asarray(res[score_out]).reshape(-1)[0]))
        labels.append(label)
        infer_ms.append((t2 - t1) * 1000.0)
        e2e_ms.append((t2 - t0) * 1000.0)

    size_mb = (xml.stat().st_size + xml.with_suffix(".bin").stat().st_size) / 1e6
    e2e_mean = statistics.fmean(e2e_ms)
    return {
        "threads_used": threads_used,
        "model_mb": round(size_mb, 1),
        "n_images": len(items),
        "warmup": warmup,
        "infer_mean_ms": round(statistics.fmean(infer_ms), 1),
        "infer_p95_ms": round(p95(infer_ms), 1),
        "e2e_mean_ms": round(e2e_mean, 1),
        "e2e_p95_ms": round(p95(e2e_ms), 1),
        "parts_per_min": round(60000.0 / e2e_mean, 1),
        "image_auroc": round(auroc(np.asarray(scores), np.asarray(labels)), 4),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--category", default="screw")
    ap.add_argument("--models", type=Path, default=REPO / "models" / "openvino")
    ap.add_argument("--data", type=Path, default=REPO / "data" / "MVTecAD")
    ap.add_argument("--precisions", nargs="+", default=["fp32", "int8"])
    ap.add_argument("--threads", type=int, default=0, help="0 = all threads (OpenVINO default)")
    ap.add_argument("--label", default=None, help='e.g. "4-thread CPU, Pi-class constraint"')
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--limit", type=int, default=0, help="only the first N test images (0 = all)")
    ap.add_argument("--out", type=Path, default=REPO / "bench" / "results.csv")
    ap.add_argument("--fresh", action="store_true", help="overwrite results.csv instead of appending")
    args = ap.parse_args()

    items = test_set(args.data / args.category / "test")
    if args.limit:
        items = items[: args.limit]
    core = ov.Core()
    label = args.label or ("all threads" if args.threads == 0 else f"{args.threads} threads")
    base = {
        "run_ts": dt.datetime.now().isoformat(timespec="seconds"),
        "machine": socket.gethostname(),
        "cpu": cpu_name(),
        "os": f"{platform.system()} {platform.release()} build {platform.version()} {platform.machine()}",
        "label": label,
        "threads_requested": args.threads if args.threads > 0 else "all",
        "openvino": ov.get_version().split("-")[0],
    }
    print(f"{base['machine']} | {base['cpu']} | {os.cpu_count()} logical CPUs | {label} | {len(items)} images")

    new = args.fresh or not args.out.exists()
    with args.out.open("w" if new else "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        if new:
            w.writeheader()
        for prec in args.precisions:
            xml = args.models / args.category / prec / "model.xml"
            row = {**base, "precision": prec.upper(), **bench_one(core, xml, args.threads, items, args.warmup)}
            w.writerow(row)
            fh.flush()
            print(
                f"{row['precision']:>4}: {row['model_mb']} MB | threads {row['threads_used']} | "
                f"infer {row['infer_mean_ms']} ms (p95 {row['infer_p95_ms']}) | "
                f"e2e {row['e2e_mean_ms']} ms (p95 {row['e2e_p95_ms']}) | "
                f"{row['parts_per_min']} parts/min | AUROC {row['image_auroc']}"
            )


if __name__ == "__main__":
    main()
