"""Read-only TIFF/cube API timings for identical frozen Scene observations and windows.

First calls are not OS cold-cache measurements. This compares the current public
APIs, including their different index/integrity checks, not universal format speed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import time

import numpy as np
from affine import Affine
from pyproj import Transformer
from shapely.geometry import shape

from psgrits.scene_archive import file_sha256
from psgrits.scene_cube import _open_segment
from psgrits.scene_cube_plan import software_versions
from psgrits.scene_cube_reader import CubeReader
from psgrits.scene_index import _archive_path, read_snapshot
from psgrits.scene_products import digest
from psgrits.scene_reader import read_scene_timeseries, resolve_scene_assets


MAX_BYTES = 256 << 20
BANDS = [6, 4, 2]


def utc(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if parsed.utcoffset() is None:
        raise ValueError("Benchmark times require an explicit timezone")
    return parsed.astimezone(timezone.utc)


def signature(values, provenance):
    """Compare every returned DN/mask byte without retaining both large results."""
    mask = np.ma.getmaskarray(values)
    result = {}
    for index, row in enumerate(provenance):
        identifier = row["observation_id"]
        if identifier in result:
            raise ValueError("Duplicate source observation in benchmark result")
        result[identifier] = {
            "acquired_utc": utc(row["acquired_utc"]).isoformat(),
            "dtype": values.dtype.str, "shape": list(values.shape[1:]),
            "dn_sha256": hashlib.sha256(memoryview(np.ascontiguousarray(values.data[index]))).hexdigest(),
            "mask_sha256": hashlib.sha256(memoryview(np.ascontiguousarray(mask[index]))).hexdigest(),
        }
    return result, int(values.data.nbytes + mask.nbytes), int((~mask).sum())


def benchmark(args):
    started = time.perf_counter()
    source_root, cube_root = args.source_root, args.cube_root
    reader = CubeReader(cube_root, snapshot=args.cube_snapshot)
    reader_open_seconds = time.perf_counter() - started
    source_plan = json.loads(_archive_path(source_root, f"plans/{args.source_plan_id}/plan.json").read_text("utf-8"))
    if digest({key: value for key, value in source_plan.items() if key not in {"plan_id", "created_utc"}})[:20] != args.source_plan_id:
        raise ValueError("Source plan identity mismatch")
    aois = _archive_path(source_root, f"inputs/{source_plan['input_id']}/download_aois.geojson")
    if file_sha256(aois) != source_plan["source_hashes"]["aois"]:
        raise ValueError("Frozen source AOI differs from the plan")
    features = [feature for feature in json.loads(aois.read_text("utf-8"))["features"]
                if str(feature.get("properties", {}).get("plot_id")) == args.plot_id]
    if len(features) != 1:
        raise ValueError("Select one existing plot in the frozen source AOI")
    point = shape(features[0]["geometry"]).representative_point()
    candidates = []
    for row in reader._scan_rows(None, 10000, source_plan_id=args.source_plan_id, plot_id=args.plot_id):
        metadata, _ = _open_segment(cube_root, row)
        if metadata["origin"]["source_plan_id"] != args.source_plan_id:
            continue
        grid = metadata["grid"]
        transformer = Transformer.from_crs(4326, grid["crs"], always_xy=True)
        x, y = (~Affine(*grid["transform"])) * transformer.transform(point.x, point.y, errcheck=True)
        if 0 <= x < grid["width"] and 0 <= y < grid["height"]:
            candidates.append((row, metadata, math.floor(x), math.floor(y)))
    if not candidates:
        raise ValueError("No cube tile contains this plot's representative point")
    # Deterministic selection is recorded; other products/grids are not silently combined.
    selected, metadata, pixel_col, pixel_row = sorted(candidates, key=lambda item: (
        item[0]["cube_product_id"], item[0]["target_grid_id"], item[0]["source_observation_id"]))[0]
    origin, grid = metadata["origin"], metadata["grid"]
    source_snapshot = args.source_snapshot or origin["source_snapshot"]
    frozen, manifest, tables = read_snapshot(source_root, source_snapshot,
        expected_manifest_sha256=None if args.source_snapshot else origin["source_snapshot_sha256"])
    if manifest["archive_id"] != origin["source_archive_id"]:
        raise ValueError("Source archive differs from cube provenance")
    windows = [row for row in tables["windows"] if row["plan_id"] == args.source_plan_id
               and row["plot_id"] == args.plot_id and row["profile"] == source_plan["profile"]]
    if not windows:
        raise ValueError("No source-plan time windows match the selected plot/profile")
    start = min(utc(row["start_utc"]) for row in windows).isoformat()
    end = max(utc(row["end_exclusive_utc"]) for row in windows).isoformat()
    source_query = dict(root=source_root, plot_id=args.plot_id, start=start, end=end,
                        profile=source_plan["profile"], plan_id=args.source_plan_id,
                        input_id=source_plan["input_id"], geometry_version=source_plan["source_hashes"]["aois"][:16],
                        snapshot=frozen.name)
    cube_query = dict(cube_product_id=selected["cube_product_id"], target_grid_id=selected["target_grid_id"],
                      start=start, end=end, source_plan_id=args.source_plan_id, plot_id=args.plot_id)
    source_rows = resolve_scene_assets(**source_query)
    cube_rows = reader.query(**cube_query)
    source_identity = {row["observation_id"]: utc(row["acquired_utc"]).isoformat() for row in source_rows}
    cube_identity = {row["source_observation_id"]: utc(row["acquired_utc"]).isoformat() for row in cube_rows}
    report = {
        "format": "psgrits-real-scene-query-benchmark", "software": software_versions(),
        "script_sha256": file_sha256(Path(__file__)), "source_root": str(source_root.resolve()),
        "cube_root": str(cube_root.resolve()), "source_plan_id": args.source_plan_id, "plot_id": args.plot_id,
        "source_snapshot": frozen.name, "source_snapshot_sha256": file_sha256(frozen / "snapshot.json"),
        "cube_snapshot": reader.generation, "cube_manifest_sha256": reader.manifest_sha256,
        "cube_reader_open_seconds": reader_open_seconds,
        "cube_product_id": selected["cube_product_id"], "target_grid_id": selected["target_grid_id"],
        "grid": grid, "time_range": {"start_inclusive": start, "end_exclusive": end},
        "bands": BANDS, "quality_policy": "clear-only", "unit_mode": "dn", "max_bytes_per_reader": MAX_BYTES,
        "source_observations": source_identity, "cube_observations": cube_identity,
        "selection": "one recorded product/tile containing the frozen plot representative point; full plan time range",
        "notes": ["First calls follow snapshot/metadata validation; no claim of OS cold caches.",
                  "Current TIFF API revalidates/resolves its source index each call; CubeReader retains its validated snapshot and checks requested chunks.",
                  "Every call's complete DN/mask bytes and observation ID/UTC are compared; different collections are skipped, not intersected.",
                  "Only this script's output-summary hashes and equivalence checks are outside reported read latency; each API's own validation remains inside timing. Outputs are released between readers and repetitions.",
                  "256 MiB limits each reader's arrays under its existing contract, not total process RSS or codec buffers.",
                  "One sample is not a general speedup, classification or geolocation accuracy result."],
        "workloads": [],
    }
    if not source_identity or source_identity != cube_identity:
        report.update(status="skipped", reason="Source and cube observation/UTC collections differ or are empty")
        return report
    if source_plan["profile"] != "sr8":
        report.update(status="skipped", reason="This benchmark requires the requested SR8 bands 6/4/2")
        return report
    chunk_size = metadata["processing"]["chunk_size"]
    requests = [("pixel_1x1", (pixel_col, pixel_row, 1, 1)),
                ("patch_64x64", (max(0, min(pixel_col - 32, grid["width"] - 64)),
                                  max(0, min(pixel_row - 32, grid["height"] - 64)), 64, 64)),
                ("tile_2048x2048", (0, 0, 2048, 2048))]
    for name, window in requests:
        col, row, width, height = window
        entry = {"name": name, "window": list(window), "requested_spatial_pixels": width * height,
                 "observation_count": len(source_identity), "bands": BANDS}
        if (col + width > grid["width"] or row + height > grid["height"]
                or (name == "tile_2048x2048" and (grid["width"], grid["height"]) != (2048, 2048))):
            entry.update(status="skipped", reason="The selected grid cannot provide the requested window/tile")
            report["workloads"].append(entry)
            continue
        transform = Affine(*grid["transform"]) * Affine.translation(col, row)
        target_grid = {"crs": grid["crs"], "transform": list(transform)[:6], "width": width, "height": height}
        elapsed = {"tiff": [], "zarr": []}
        expected = None
        try:
            for repeat in range(args.repeat + 1):
                for route in ("tiff", "zarr"):
                    before = time.perf_counter()
                    if route == "tiff":
                        values, provenance = read_scene_timeseries(**source_query, bands=BANDS, target_grid=target_grid,
                            quality_policy="clear-only", max_bytes=MAX_BYTES, chunk_size=chunk_size)
                    else:
                        result = reader.read_window(**cube_query, window=window, bands=BANDS,
                                                     quality_policy="clear-only", max_bytes=MAX_BYTES)
                        values = result["values"]
                    seconds = time.perf_counter() - before
                    if route == "zarr":
                        provenance = [{"observation_id": identifier, "acquired_utc": acquired}
                                      for identifier, acquired in zip(result["observation_ids"], result["acquired_utc"])]
                    actual, payload_bytes, valid_values = signature(values, provenance)
                    if {key: row["acquired_utc"] for key, row in actual.items()} != source_identity:
                        raise ValueError("A measured call changed its observation/UTC collection")
                    if expected is None:
                        expected = actual
                    elif actual != expected:
                        raise ValueError(f"Complete DN/mask/provenance comparison failed for {route}, repeat={repeat}")
                    elapsed[route].append(seconds)
                    entry.update(returned_dn_and_mask_bytes=payload_bytes, valid_band_values=valid_values)
                    del values, provenance
                    if route == "zarr":
                        del result
            entry.update(status="passed", comparison="all DN/mask bytes and full observation ID/UTC equal",
                         result_sha256=expected, timing={route: {
                             "first_seconds": values[0], "repeat_seconds": values[1:],
                             "repeat_median_seconds": statistics.median(values[1:])}
                             for route, values in elapsed.items()})
        except MemoryError as exc:
            entry.update(status="skipped", reason=f"Reader array budget: {exc}")
        except Exception as exc:
            entry.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        report["workloads"].append(entry)
    report["status"] = ("failed" if any(row["status"] == "failed" for row in report["workloads"]) else
                        "passed" if all(row["status"] == "passed" for row in report["workloads"]) else "partial")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source-root", "cube-root", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--source-plan-id", required=True)
    parser.add_argument("--plot-id", required=True)
    parser.add_argument("--source-snapshot", help="Override the provenance-pinned original snapshot, without taking intersections")
    parser.add_argument("--cube-snapshot", help="Pin a cube generation; default pins CURRENT when opened")
    parser.add_argument("--repeat", type=int, default=3, help="Measured repeats after the first measured call")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{20}", args.source_plan_id) or not 1 <= args.repeat <= 100:
        parser.error("source-plan-id must be a full 20-hex ID; repeat must be 1..100")
    if any(args.report.resolve().is_relative_to(root.resolve()) for root in (args.source_root, args.cube_root)):
        parser.error("Report must be outside both read-only input archives")
    try:
        report = benchmark(args)
    except Exception as exc:
        report = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), "utf-8")
    print(json.dumps({"report": str(args.report), "status": report["status"]}))
    return 0 if report["status"] == "passed" else 2 if report["status"] in {"partial", "skipped"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
