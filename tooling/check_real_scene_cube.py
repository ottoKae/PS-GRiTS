"""Bounded, offline TIFF -> Scene cube checks; optional full-grid mode, never orders or rewrites imagery.

Run source/cube CLI verifiers separately for full-file integrity. This script compares an
independent Rasterio/GDAL warp and inverse pixel samples, not the writer's chunk helpers.
It does not measure geolocation, classification accuracy, or operating-system cold caches.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import tempfile
import time

import numpy as np
import rasterio
from affine import Affine
from pyproj import Transformer
from rasterio.enums import MaskFlags, Resampling
from rasterio.warp import reproject
from rasterio.windows import Window

from psgrits.scene_cube import _open_segment
from psgrits.scene_cube_reader import CubeReader
from psgrits.scene_index import _archive_path


def utc(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if parsed.utcoffset() is None:
        raise ValueError("Source acquisition has no timezone")
    return parsed.astimezone(timezone.utc)


def equal(actual, expected, label):
    if actual.shape != expected.shape:
        raise ValueError(f"{label}: shape {actual.shape} != {expected.shape}")
    count = int(np.count_nonzero(actual != expected))
    if count:
        raise ValueError(f"{label}: {count}/{actual.size} mismatching values")


def reference(source, grid, window, *, quality=False, max_source_pixels=262144):
    """Independently bound a larger native window; no source nodata implicit in the warp."""
    col, row, width, height = window
    target = Affine(*grid["transform"]) * Affine.translation(col, row)
    target_to_source = Transformer.from_crs(grid["crs"], source.crs, always_xy=True)
    inverse = ~source.transform
    points = []
    for fraction in np.linspace(0, 1, 65):
        for x, y in ((fraction * width, 0), (fraction * width, height),
                     (0, fraction * height), (width, fraction * height)):
            points.append(inverse * target_to_source.transform(*(target * (x, y)), errcheck=True))
    if not np.isfinite(points).all():
        raise ValueError("Reference source bounds are non-finite")
    left = max(0, math.floor(min(x for x, _ in points)) - 32)
    top = max(0, math.floor(min(y for _, y in points)) - 32)
    right = min(source.width, math.ceil(max(x for x, _ in points)) + 32)
    bottom = min(source.height, math.ceil(max(y for _, y in points)) + 32)
    pixels = np.zeros((source.count, height, width), dtype=source.dtypes[0])
    mask = np.zeros(pixels.shape, dtype="uint8")
    if right <= left or bottom <= top:
        return pixels, mask.astype(bool)
    if (right - left) * (bottom - top) > max_source_pixels:
        raise MemoryError("Reference source window exceeds max_source_pixels; reduce --window-size")
    native = Window(left, top, right - left, bottom - top)
    raw, validity = source.read(window=native), source.read_masks(window=native)
    if quality:
        for index, flags in enumerate(source.mask_flag_enums):
            if MaskFlags.per_dataset not in flags and MaskFlags.alpha not in flags:
                validity[index] = 255  # A zero UDM class is meaningful, not missing data.
    else:
        validity[~np.isfinite(raw)] = 0
    options = dict(src_transform=source.window_transform(native), src_crs=source.crs,
                   dst_transform=target, dst_crs=grid["crs"], resampling=Resampling.nearest,
                   num_threads=1, warp_mem_limit=32)
    reproject(raw, pixels, **options)
    reproject(validity, mask, **options)
    return pixels, mask > 0


def inverse_samples(source, grid, window, actual):
    """Direct nearest pixel lookup, independent of GDAL warp; flag boundary ambiguity."""
    col, row, width, height = window
    forward = Transformer.from_crs(grid["crs"], source.crs, always_xy=True)
    inverse, target = ~source.transform, Affine(*grid["transform"])
    result = {"checked": 0, "outside_source": 0, "ambiguous_pixel_boundary": 0}
    for y in sorted({0, height // 2, height - 1}):
        for x in sorted({0, width // 2, width - 1}):
            sx, sy = inverse * forward.transform(*(target * (col + x + .5, row + y + .5)), errcheck=True)
            if min(abs(sx - round(sx)), abs(sy - round(sy))) < 1e-6:
                result["ambiguous_pixel_boundary"] += 1
                continue
            if not (0 <= sx < source.width and 0 <= sy < source.height):
                result["outside_source"] += 1
                continue
            expected = source.read(window=Window(math.floor(sx), math.floor(sy), 1, 1))[:, 0, 0]
            equal(actual[:, y, x], expected, "inverse-mapped source DN")
            result["checked"] += 1
    return result


def quality_reference(udm, coverage, version):
    known = (coverage.all(axis=0) & (udm[:6] <= 1).all(axis=0)
             & (udm[:6].sum(axis=0) == 1) & (udm[6] <= 100) & ((udm[7] & 1) == 0))
    if version == "UDM2.1":
        known &= udm[4] == 0
    if version not in {"UDM2", "UDM2.0", "UDM2.1"}:
        known[:] = False
    return known, known & (udm[0] == 1) & (udm[7] == 0)


def sample_windows(grid, chunks, source, size):
    width, height = grid["width"], grid["height"]
    w, h = min(size, width), min(size, height)
    positions = [(0, 0), (width - w, 0), (0, height - h), (width - w, height - h),
                 ((width - w) // 2, (height - h) // 2),
                 (chunks[-1] - w // 2, chunks[-2] - h // 2)]
    # Select one window around the source center as well as fixed target edges/seams.
    transform = Transformer.from_crs(source.crs, grid["crs"], always_xy=True)
    center = (~Affine(*grid["transform"])) * transform.transform(
        *(source.transform * (source.width / 2, source.height / 2)), errcheck=True)
    positions.append((round(center[0]) - w // 2, round(center[1]) - h // 2))
    return sorted({(max(0, min(x, width - w)), max(0, min(y, height - h)), w, h) for x, y in positions})


def area_check(reader, query, grid, window):
    from shapely.geometry import Polygon
    from psgrits.scene_area import area_weights, summarize_class_areas
    col, row, width, height = window
    width, height = min(width, 16), min(height, 16)
    affine = Affine(*grid["transform"])
    geometry = Polygon([affine * point for point in ((col + .25, row + .25),
        (col + width - .25, row + .25), (col + width - .25, row + height - .25),
        (col + .25, row + height - .25))])
    window = (col, row, width, height)
    weights = area_weights(grid, geometry, geometry_crs=grid["crs"], window=window)
    tolerance = max(1e-3, weights["requested_area_m2"] * 1e-6)
    if abs(weights["represented_area_m2"] - weights["requested_area_m2"]) > tolerance:
        raise ValueError("Bounded fractional-pixel core area does not close")
    split = None
    if width > 1:
        cut = width // 2
        split = sum(area_weights(grid, geometry, geometry_crs=grid["crs"], window=part)["represented_area_m2"]
                    for part in ((col, row, cut, height), (col + cut, row, width - cut, height)))
        if abs(split - weights["represented_area_m2"]) > tolerance:
            raise ValueError("Split core area differs from one-window area")
    image = reader.read_window(**query, window=window, bands=[1], quality_policy="clear-only")
    valid = ~np.ma.getmaskarray(image["values"])[0, 0]
    totals = summarize_class_areas(weights, np.zeros((height, width), "uint8"),
                                   analysis_valid=valid, class_values=[0])
    if abs(totals["class_area_m2"][0] + totals["unknown_area_m2"] - totals["requested_area_m2"]) > tolerance:
        raise ValueError("Known/unknown area denominator does not close")
    return {"status": "passed", "geometry": "fractional-pixel rectangle in a sampled core; not a land-cover estimate",
            "window": list(window), "represented_area_m2": weights["represented_area_m2"],
            "split_area_m2": split, "totals": totals}


def compare_store(source_root, cube_root, record, reader, all_records, args):
    started = time.perf_counter()
    metadata, group = _open_segment(cube_root, record)
    source, grid = metadata["source"], metadata["grid"]
    if max(grid["width"], grid["height"]) > 32768:
        raise MemoryError("Coordinate axes exceed this bounded check's 32768-pixel dimension limit")
    affine = Affine(*grid["transform"])
    equal(group["x"][:], affine.c + (np.arange(grid["width"]) + .5) * affine.a, "pixel-center x")
    equal(group["y"][:], affine.f + (np.arange(grid["height"]) + .5) * affine.e, "pixel-center y")
    archive_id = json.loads((source_root / "archive.json").read_text("utf-8"))["archive_id"]
    if archive_id != metadata["origin"]["source_archive_id"]:
        raise ValueError("Source archive differs from the cube provenance")
    paths = {role: _archive_path(source_root, asset["relative_path"]) for role, asset in source["assets"].items()}
    item = json.loads(paths["metadata"].read_text("utf-8"))
    acquired = utc(source["acquired_utc"])
    if utc(record["acquired_utc"]) != acquired or utc(item["properties"]["acquired"]) != acquired:
        raise ValueError("Raw metadata, cube record and provenance acquisition times differ")
    microseconds = (acquired - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(microseconds=1)
    if int(group["acquired_utc"][0]) != microseconds:
        raise ValueError("Stored acquisition epoch differs from original metadata")
    query = dict(cube_product_id=record["cube_product_id"], target_grid_id=record["target_grid_id"],
                 start=acquired, end=acquired + timedelta(microseconds=1),
                 observation_ids=[record["source_observation_id"]])
    if len(reader.query(**query)) != 1:
        raise ValueError("UTC start-inclusive query lost an observation")
    before = {**query, "start": acquired - timedelta(microseconds=1), "end": acquired}
    del before["observation_ids"]
    if reader.query(**before):
        raise ValueError("UTC end-exclusive query included its upper-bound observation")
    samples, elapsed = [], []
    with rasterio.open(paths["image"]) as image:
        header = source["header"]
        if (image.width != header["width"] or image.height != header["height"]
                or image.count != header["count"] or list(image.transform)[:6] != header["transform"]
                or image.crs != rasterio.crs.CRS.from_user_input(header["crs_wkt"])):
            raise ValueError("Actual TIFF grid/header differs from frozen provenance")
        windows = sample_windows(grid, group["image"].chunks, image, args.window_size)
        check_windows = ([(x, y, min(256, grid["width"] - x), min(256, grid["height"] - y))
                          for y in range(0, grid["height"], 256) for x in range(0, grid["width"], 256)]
                         if args.full_grid else windows)
        quality = rasterio.open(paths["quality"]) if "quality" in paths else None
        try:
            for window_index, window in enumerate(check_windows):
                col, row, width, height = window
                expected, valid = reference(image, grid, window, max_source_pixels=args.max_source_pixels)
                selection = (0, slice(None), slice(row, row + height), slice(col, col + width))
                planes = (0, slice(row, row + height), slice(col, col + width))
                if args.full_grid:
                    equal(group["image"][selection], expected, "GDAL reference DN")
                    equal(group["band_valid"][selection], valid, "GDAL reference source validity")
                else:
                    observed = reader.read_window(**query, window=window, quality_policy="observed")
                    equal(observed["values"].data[0], expected, "GDAL reference DN")
                    equal(observed["band_valid"][0], valid, "GDAL reference source validity")
                if quality:
                    udm, coverage = reference(quality, grid, window, quality=True,
                                              max_source_pixels=args.max_source_pixels)
                    equal(group["udm"][selection], udm, "GDAL reference UDM")
                    known, clear = quality_reference(udm, coverage, source["udm_version"])
                else:
                    known, clear = np.zeros((height, width), bool), np.zeros((height, width), bool)
                    equal(group["udm"][selection], np.zeros((8, height, width), "uint8"), "missing UDM fill")
                equal(group["quality_known"][planes] if args.full_grid else observed["quality_known"][0], known, "quality_known")
                equal(group["clear"][planes] if args.full_grid else observed["clear"][0], clear, "clear")
                check = udm_check = "not-sampled; full-grid mode checks inverse mapping on first window only"
                if not args.full_grid or window_index == 0:
                    if args.full_grid:
                        observed = reader.read_window(**query, window=window, quality_policy="observed")
                        equal(observed["values"].data[0], expected, "reader/reference DN")
                        equal(observed["band_valid"][0], valid, "reader/reference validity")
                    equal(np.ma.getmaskarray(observed["values"])[0], ~valid, "observed policy")
                    filtered = reader.read_window(**query, window=window, quality_policy="clear-only")
                    equal(np.ma.getmaskarray(filtered["values"])[0], ~valid | ~(known & clear)[None], "clear-only policy")
                    positions = [(0, 0), (width // 2, height // 2), (width - 1, height - 1)]
                    xy = [Affine(*grid["transform"]) * (col + x + .5, row + y + .5) for x, y in positions]
                    points = reader.read_points(**query, points=xy, point_crs=grid["crs"], quality_policy="observed")
                    equal(points["values"].data[0], np.stack([expected[:, y, x] for x, y in positions], axis=1), "point/window DN")
                    equal(np.ma.getmaskarray(points["values"])[0], np.stack([~valid[:, y, x] for x, y in positions], axis=1), "point/window masks")
                    check = inverse_samples(image, grid, window, expected)
                    udm_check = inverse_samples(quality, grid, window, udm) if quality else "not-covered"
                samples.append({"window": list(window), "status": "passed", "valid_band_pixels": int(valid.sum()),
                                "unknown_quality_pixels": int((valid.any(axis=0) & ~known).sum()),
                                "clear_pixels": int(clear.sum()), "inverse_mapping": check,
                                "udm_inverse_mapping": udm_check})
        finally:
            if quality:
                quality.close()
    # First measured call follows validation: neither this nor a new reader means a cold OS cache.
    for _ in range(3):
        stamp = time.perf_counter()
        measured = reader.read_window(**query, window=windows[0], quality_policy="observed")
        elapsed.append(time.perf_counter() - stamp)
    halo = {"status": "not-covered", "reason": "explicit target; no UTM neighborhood family"}
    if grid.get("grid_spec", {}).get("kind") == "utm":
        window = windows[0]
        candidates = [row for row in all_records if row["cube_product_id"] == record["cube_product_id"]
                      and row["source_observation_id"] == record["source_observation_id"]]
        tx, ty = map(int, record["tile_id"].split("_"))
        addresses = {row["tile_id"] for row in candidates}
        if f"{tx + 1}_{ty}" in addresses:
            window = (grid["width"] - windows[0][2], windows[0][1], *windows[0][2:])
        elif f"{tx}_{ty - 1}" in addresses:
            window = (windows[0][0], grid["height"] - windows[0][3], *windows[0][2:])
        neighborhood = reader.read_neighborhood(**query, window=window, halo_pixels=2, quality_policy="observed")
        core = reader.read_window(**query, window=window, quality_policy="observed")
        x, y, w, h = neighborhood["core_window"]
        equal(neighborhood["values"].data[..., y:y+h, x:x+w], core["values"].data, "halo/core DN")
        equal(np.ma.getmaskarray(neighborhood["values"])[..., y:y+h, x:x+w], np.ma.getmaskarray(core["values"]), "halo/core validity")
        neighbors = neighborhood["neighbor_status"]
        actual = [item for item in neighbors if item["status"] == "available" and item.get("slice_id") != record["slice_id"]]
        expanded = neighborhood["grid"]
        expanded_window = (0, 0, expanded["width"], expanded["height"])
        with rasterio.open(paths["image"]) as image:
            halo_dn, halo_valid = reference(image, expanded, expanded_window, max_source_pixels=args.max_source_pixels)
        halo_known = np.zeros((expanded["height"], expanded["width"]), bool)
        halo_clear = halo_known.copy()
        if "quality" in paths:
            with rasterio.open(paths["quality"]) as quality:
                halo_udm, halo_coverage = reference(quality, expanded, expanded_window, quality=True,
                                                   max_source_pixels=args.max_source_pixels)
            halo_known, halo_clear = quality_reference(halo_udm, halo_coverage, source["udm_version"])
        for neighbor in neighbors:
            nx, ny, nw, nh = neighbor["window"]
            section = (..., slice(ny, ny + nh), slice(nx, nx + nw))
            if neighbor["status"] == "available":
                equal(neighborhood["values"].data[0][section], halo_dn[section], "independent halo DN")
                equal(neighborhood["band_valid"][0][section], halo_valid[section], "independent halo validity")
                equal(neighborhood["quality_known"][0][section], halo_known[section], "independent halo quality_known")
                equal(neighborhood["clear"][0][section], halo_clear[section], "independent halo clear")
            elif (neighborhood["band_valid"][0][section].any()
                  or neighborhood["quality_known"][0][section].any() or neighborhood["clear"][0][section].any()):
                raise ValueError("Missing neighbor was substituted with valid or known pixels")
        halo = {"status": "passed", "core_equal": True, "neighbor_pixels": "covered" if actual else "not-covered",
                "reference": "independent expanded-grid GDAL reference for each available tile region; missing regions remain invalid",
                "neighbor_status": neighbors}
    xarray_result = {"status": "not-covered", "reason": "xarray is not installed"}
    if find_spec("xarray"):
        import xarray as xr
        col, row, w, h = windows[0]
        for decode in (False, True):
            with xr.open_zarr(cube_root / record["store_path"], chunks=None, consolidated=False, decode_cf=decode) as dataset:
                if dataset.image.dims != ("observation", "band", "y", "x") or dataset.image.dtype != group["image"].dtype:
                    raise ValueError("Xarray dimensions or raw DN dtype differ")
                for name in ("image", "band_valid", "udm", "quality_known", "clear"):
                    value = dataset[name].isel(y=slice(row, row+h), x=slice(col, col+w)).values
                    actual = group[name][..., row:row+h, col:col+w]
                    equal(value, actual, f"Xarray {name} decode_cf={decode}")
                equal(dataset.x.values[col:col+w], group["x"][col:col+w], "Xarray x")
                equal(dataset.y.values[row:row+h], group["y"][row:row+h], "Xarray y")
                stamp = dataset.acquired_utc.values[0]
                expected_time = np.datetime64(acquired.replace(tzinfo=None), "us") if decode else microseconds
                if stamp != expected_time:
                    raise ValueError("Xarray UTC decode differs")
        xarray_result = {"status": "passed", "version": xr.__version__, "decode_cf": [False, True]}
    area = {"status": "not-covered", "reason": "area function supports WGS84 UTM/3857 only"}
    epsg = rasterio.crs.CRS.from_user_input(grid["crs"]).to_epsg()
    if epsg in {3857, *range(32601, 32661), *range(32701, 32761)}:
        area = area_check(reader, query, grid, windows[0])
    return {"slice_id": record["slice_id"], "source_observation_id": record["source_observation_id"],
            "status": "passed", "windows": samples, "utc": "passed", "reader_points_windows": "passed",
            "grid_coverage": {"mode": "full-grid" if args.full_grid else "sampled",
                              "complete": bool(args.full_grid), "grid_spatial_pixels": grid["width"] * grid["height"],
                              "checked_spatial_pixels_including_sample_overlap": sum(w * h for _, _, w, h in check_windows),
                              "comparison_windows": len(check_windows),
                              "arrays": ["image", "band_valid", "udm", "quality_known", "clear"]},
            "halo": halo, "core_area": area, "xarray": xarray_result,
            "valid_source_pixels": "covered" if any(sample["valid_band_pixels"] for sample in samples) else "not-covered",
            "timing": {"first_measured_seconds": elapsed[0], "repeat_seconds": elapsed[1:],
                       "repeat_median_seconds": statistics.median(elapsed[1:]),
                       "result_data_bytes": measured["values"].data.nbytes,
                       "note": "same reader after validation; includes requested-chunk verification; not cold-cache timing"},
            "total_check_seconds": time.perf_counter() - started}


def check(source_root, cube_root, args):
    from psgrits.scene_cube_plan import software_versions
    source_root, cube_root = Path(source_root), Path(cube_root)
    started = time.perf_counter()
    reader = CubeReader(cube_root)
    opening = time.perf_counter() - started
    rows = reader._scan_rows(None, 10000)
    selected = rows[:args.max_stores]
    report = {"format": "psgrits-real-scene-cube-sampled-check", "source_root": str(source_root.resolve()),
              "cube_root": str(cube_root.resolve()), "software": software_versions(),
              "checker_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "cube_snapshot": reader.generation, "manifest_sha256": reader.manifest_sha256,
              "reader_open_seconds": opening, "stores_available": len(rows), "stores_selected": len(selected),
              "selection_scope": "the pinned verified cube index, with a diagnostic limit of 10000 records",
              "full_file_integrity": "not-run; run scene-verify and scene-cube-verify separately",
              "mode": "full-grid" if args.full_grid else "sampled",
              "scope": "computational consistency of selected stores; full-grid covers every target pixel only when requested; not source authenticity or scientific geolocation accuracy",
              "limits": {"window_size": args.window_size, "max_source_pixels": args.max_source_pixels,
                         "full_grid_block_size": 256 if args.full_grid else None,
                         "max_stores": args.max_stores, "max_index_records": 10000, "max_axis_pixels": 32768,
                         "gdal_cache_bytes": 64 << 20, "warp_memory_mib": 32}, "stores": [],
              "not_covered": ["scientific coregistration", "classification accuracy", "statistical area accuracy",
                              "network/order retry; this check never sends requests or mutates archives"]}
    for row in selected:
        try:
            with rasterio.Env(GDAL_CACHEMAX=64 << 20):
                report["stores"].append(compare_store(source_root, cube_root, row, reader, rows, args))
        except Exception as exc:
            report["stores"].append({"slice_id": row["slice_id"], "status": "failed",
                                     "error": f"{type(exc).__name__}: {exc}"})
    groups = defaultdict(list)
    for row in selected:
        groups[(row["cube_product_id"], row["target_grid_id"], utc(row["acquired_utc"]).date().isoformat())].append(row)
    same_day = []
    for (product, grid, day), members in groups.items():
        if len({row["scene_key"] for row in members}) < 2:
            continue
        query = reader.query(cube_product_id=product, target_grid_id=grid, start=day + "T00:00:00Z",
                             end=utc(day + "T00:00:00Z") + timedelta(days=1),
                             observation_ids=[row["source_observation_id"] for row in members])
        same_day.append({"date": day, "target_grid_id": grid, "expected": len(members), "found": len(query),
                         "status": "passed" if len(query) == len(members) else "failed"})
    report["same_day"] = same_day or {"status": "not-covered", "reason": "no selected same-day distinct scenes on one product/tile"}
    report["multi_date"] = "covered" if len({utc(row["acquired_utc"]).date() for row in selected}) > 1 else "not-covered"
    if len(rows) > len(selected):
        report["not_covered"].append(f"{len(rows) - len(selected)} stores excluded by max_stores")
    report["sampled_checks_passed"] = bool(selected) and all(row["status"] == "passed" for row in report["stores"]) and all(
        row["status"] == "passed" for row in same_day)
    report["checks_passed"] = report["sampled_checks_passed"]  # Preserve the existing consumer key.
    report["selected_stores_full_grid_passed"] = bool(args.full_grid and report["checks_passed"])
    report["all_snapshot_stores_selected"] = len(rows) == len(selected)
    report["comparison_windows_completed"] = sum(len(row.get("windows", [])) for row in report["stores"])
    report["spatial_pixels_checked_including_sample_overlap"] = sum(
        row.get("grid_coverage", {}).get("checked_spatial_pixels_including_sample_overlap", 0) for row in report["stores"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--cube-root", type=Path)
    parser.add_argument("--report", type=Path, required=True, help="JSON report outside both input archives")
    parser.add_argument("--max-stores", type=int, default=16)
    parser.add_argument("--window-size", type=int, default=64)
    parser.add_argument("--max-source-pixels", type=int, default=262144)
    parser.add_argument("--full-grid", action="store_true",
                        help="Compare every selected store pixel in fixed 256x256 windows; other API checks remain bounded per store")
    parser.add_argument("--self-test", action="store_true", help="Use existing synthetic GeoTIFF fixtures in a temporary directory")
    args = parser.parse_args()
    if min(args.max_stores, args.window_size, args.max_source_pixels) < 1 or args.window_size > 256:
        parser.error("Limits must be positive; window-size is at most 256")
    if not args.self_test and (args.source_root is None or args.cube_root is None):
        parser.error("--source-root and --cube-root are required")
    if not args.self_test and any(args.report.resolve().is_relative_to(root.resolve())
                                 for root in (args.source_root, args.cube_root)):
        parser.error("--report must be outside the source and cube archives; neither archive is modified")
    try:
        if args.self_test:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
            from test_scene_cube import make_archive
            from psgrits.scene_cube import ingest_plan
            from psgrits.scene_cube_plan import build_cube_plan
            with tempfile.TemporaryDirectory() as temporary:
                folder = Path(temporary)
                fixture = make_archive(folder / "source")
                cube = folder / "cube"
                plan, _ = build_cube_plan(source_root=fixture["archive"].root, root=cube,
                    source_plan_id=fixture["source_plan"]["plan_id"],
                    # Exercise a full 256 block and non-divisible edge blocks without larger raw TIFFs.
                    grid_spec={"kind": "utm", "crs": "EPSG:32617", "resolution": 3,
                               "tile_size": 264 if args.full_grid else 8},
                    chunk_size=128 if args.full_grid else 2, max_output_bytes=16 << 20, min_free_gib=0)
                ingest_plan(plan, source_root=fixture["archive"].root, root=cube)
                report = check(fixture["archive"].root, cube, args)
                report["data_origin"] = "synthetic fixture, not Planet data"
        else:
            report = check(args.source_root, args.cube_root, args)
    except Exception as exc:
        report = {"sampled_checks_passed": False, "error": f"{type(exc).__name__}: {exc}"}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), "utf-8")
    print(json.dumps({"report": str(args.report), "sampled_checks_passed": report["sampled_checks_passed"]}))
    return 0 if report["sampled_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
