"""Fresh-process read benchmark for one Zarr A/B candidate root."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import statistics
import time
from pathlib import Path

import imagecodecs.zarr as imagecodecs_zarr
import numpy as np
import zarr
from PIL import Image


def percentile(values: list[float], q: float) -> float:
    return float(np.percentile(np.asarray(values), q))


def summary(values: list[float]) -> dict:
    return {
        "n": len(values),
        "p50_seconds": statistics.median(values),
        "p95_seconds": percentile(values, 95),
        "minimum_seconds": min(values),
        "maximum_seconds": max(values),
    }


def main(args: argparse.Namespace) -> int:
    imagecodecs_zarr.register_codecs()
    process_started = time.perf_counter()
    started = time.perf_counter()
    stores = sorted(args.candidate_root.glob("*.zarr"))
    groups = [zarr.open_group(str(path), mode="r") for path in stores]
    resolver_seconds = time.perf_counter() - started
    arrays = [
        [group[f"image/band_{index}"] for index in range(1, 5)]
        for group in groups
    ]
    result = {
        "candidate": args.candidate_root.name,
        "round": args.round,
        "seed": args.seed,
        "stores": [str(path) for path in stores],
        "resolver_seconds": resolver_seconds,
        "tasks": {},
    }
    if not stores:
        raise RuntimeError(f"No Zarr stores below {args.candidate_root}")

    for size in (256, 512, 1024):
        rng = random.Random(args.seed + size)
        times = []
        for _ in range(args.requests):
            store_index = rng.randrange(len(arrays))
            selected = arrays[store_index]
            time_index = rng.randrange(selected[0].shape[0])
            row = rng.randrange(selected[0].shape[1] - size + 1)
            col = rng.randrange(selected[0].shape[2] - size + 1)
            started = time.perf_counter()
            rgba = np.stack(
                [
                    np.asarray(array[time_index, row : row + size, col : col + size])
                    for array in selected
                ],
                axis=-1,
            )
            if rgba.shape != (size, size, 4):
                raise RuntimeError("Unexpected RGBA shape")
            times.append(time.perf_counter() - started)
        result["tasks"][f"rgba_{size}"] = summary(times)

    rng = random.Random(args.seed + 160256)
    model_times = []
    for _ in range(args.short_rounds):
        requests = []
        for _ in range(16):
            store_index = rng.randrange(len(arrays))
            selected = arrays[store_index]
            requests.append(
                (
                    selected,
                    rng.randrange(selected[0].shape[0]),
                    rng.randrange(selected[0].shape[1] - 256 + 1),
                    rng.randrange(selected[0].shape[2] - 256 + 1),
                )
            )
        started = time.perf_counter()
        batch = np.stack(
            [
                np.stack(
                    [np.asarray(array[t, row : row + 256, col : col + 256]) for array in selected[:3]],
                    axis=0,
                )
                for selected, t, row, col in requests
            ]
        ).astype(np.float32)
        batch /= 255.0
        if batch.shape != (16, 3, 256, 256):
            raise RuntimeError("Unexpected model batch shape")
        model_times.append(time.perf_counter() - started)
    result["tasks"]["model_rgb_nchw_16x256"] = summary(model_times)

    plot_times = []
    png_hashes = []
    plot_dir = args.output.parent / "plot_benchmark"
    plot_dir.mkdir(parents=True, exist_ok=True)
    selected = arrays[0]
    for iteration in range(args.short_rounds):
        started = time.perf_counter()
        canvas = np.zeros((1024, 1536, 4), dtype=np.uint8)
        for panel in range(6):
            time_index = panel % selected[0].shape[0]
            rgba = np.stack(
                [np.asarray(array[time_index, :512, :512]) for array in selected], axis=-1
            )
            row, col = divmod(panel, 3)
            canvas[row * 512 : (row + 1) * 512, col * 512 : (col + 1) * 512] = rgba
        target = plot_dir / f"{args.candidate_root.name}_{args.round}_{iteration}.png"
        Image.fromarray(canvas, mode="RGBA").save(target)
        plot_times.append(time.perf_counter() - started)
        png_hashes.append(hashlib.sha256(target.read_bytes()).hexdigest())
    result["tasks"]["plot_6x512_png"] = summary(plot_times)
    result["plot_png_sha256"] = png_hashes
    result["process_seconds"] = time.perf_counter() - process_started
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--candidate-root", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--round", required=True)
    result.add_argument("--seed", type=int, default=20260920)
    result.add_argument("--requests", type=int, default=100)
    result.add_argument("--short-rounds", type=int, default=5)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
