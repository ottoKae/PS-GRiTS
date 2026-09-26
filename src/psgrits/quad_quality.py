"""Plot-local monthly UDM2 statistics from committed full-quad Zarr components."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

from .b0_archive import IndexCacheLocalStore, active_representations, shared_index_cache
from .cube import active_components


FIELDS = ("plot_id", "month", "series_id", "mosaic_ids", "quad_ids", "status",
          "coverage_fraction", "quality_known_fraction", "valid_pixels", "quality_known_pixels",
          "clear_fraction", "cloud_fraction", "cloud_shadow_fraction", "haze_fraction",
          "snow_fraction", "unusable_fraction", "method_version", "image_committed",
          "image_integrity_status", "udm2_present", "quality_reason", "expected_quad_count",
          "committed_quad_count", "quality_quad_count")


def _read_feature_geometries(path: Path) -> dict[str, dict]:
    source = json.loads(path.read_text(encoding="utf-8-sig"))
    if source.get("type") != "FeatureCollection":
        raise ValueError("Expected research-polygon FeatureCollection")
    result = {}
    for feature in source.get("features", []):
        plot_id = str((feature.get("properties") or {}).get("plot_id", ""))
        if not plot_id or plot_id in result:
            raise ValueError("Research polygons need unique plot_id")
        result[plot_id] = feature["geometry"]
    return result


def _same_grid(image: dict, quality: dict, root: Path) -> bool:
    if image["grid_id"] != quality["grid_id"]:
        return False
    image_meta = json.loads((root / image["metadata_path"]).read_text(encoding="utf-8"))
    quality_meta = json.loads((root / quality["metadata_path"]).read_text(encoding="utf-8"))
    for field in ("width", "height", "transform", "crs_wkt"):
        if image_meta["header"][field] != quality_meta["header"][field]:
            return False
    return True


def _window_for_geometry(native_geometry, transform, width: int, height: int):
    from rasterio.transform import rowcol
    minx, miny, maxx, maxy = native_geometry.bounds
    corners = [(minx, miny), (minx, maxy), (maxx, miny), (maxx, maxy)]
    rows, cols = zip(*(rowcol(transform, x, y) for x, y in corners))
    row_start = max(0, min(rows) - 1)
    col_start = max(0, min(cols) - 1)
    row_stop = min(height, max(rows) + 2)
    col_stop = min(width, max(cols) + 2)
    if row_start >= row_stop or col_start >= col_stop:
        return None
    return row_start, row_stop, col_start, col_stop


def _measure_quad(root: Path, image: dict, quality: dict | None, geometry: dict) -> dict:
    import imagecodecs.zarr as imagecodecs_zarr
    import numpy as np
    import zarr
    from rasterio.features import geometry_mask
    from rasterio.transform import Affine
    from rasterio.warp import transform_geom
    from rasterio.windows import Window, transform as window_transform
    from shapely.geometry import shape
    from .scene_quality import decode_udm2

    info = json.loads((root / image["metadata_path"]).read_text(encoding="utf-8"))["header"]
    affine = Affine(*info["transform"])
    if affine.b or affine.d:
        raise ValueError("Rotated quad grid needs a separate QA path")
    native = shape(transform_geom("EPSG:4326", info["crs_wkt"], geometry))
    window = _window_for_geometry(native, affine, info["width"], info["height"])
    if window is None:
        return {"inside": 0, "valid": 0, "known": 0, "clear": 0, "cloud": 0,
                "shadow": 0, "haze": 0, "snow": 0, "unusable": 0}
    r0, r1, c0, c1 = window
    window_transform_ = window_transform(Window(c0, r0, c1 - c0, r1 - r0), affine)
    inside = geometry_mask([native.__geo_interface__], out_shape=(r1 - r0, c1 - c0),
                           transform=window_transform_, invert=True)
    imagecodecs_zarr.register_codecs()
    if image.get("archive_format") == "b0":
        store = IndexCacheLocalStore(root / image["store_path"],
                                     index_cache=shared_index_cache())
        image_store = zarr.open_group(store=store, mode="r")[image["component"]]
    else:
        image_store = zarr.open_group(str(root / image["store_path"]), mode="r")[image["component"]]
    region = (image["slot"], slice(r0, r1), slice(c0, c1))
    alpha = next((band["index"] for band in info["bands"] if band["colorinterp"] == "alpha"), None)
    valid = inside & (image_store["mask_1"][region] > 0)
    if alpha is not None:
        valid &= image_store[f"band_{alpha}"][region] > 0
    result = {"inside": int(np.count_nonzero(inside)), "valid": int(np.count_nonzero(valid)),
              "known": 0, "clear": 0, "cloud": 0, "shadow": 0, "haze": 0,
              "snow": 0, "unusable": 0}
    if quality is None:
        return result
    if not _same_grid(image, quality, root):
        result["incompatible_quality_grid"] = True
        return result
    quality_info = json.loads((root / quality["metadata_path"]).read_text(encoding="utf-8"))["header"]
    if quality_info["count"] != 8:
        result["unknown_quality_schema"] = True
        return result
    q = zarr.open_group(str(root / quality["store_path"]), mode="r")[quality["component"]]
    qregion = (quality["slot"], slice(r0, r1), slice(c0, c1))
    udm = np.stack([q[f"band_{index}"][qregion] for index in range(1, 9)])
    coverage = valid.copy()
    for band in quality_info["bands"]:
        # As in the Scene reader, categorical zero is valid; only explicit masks constrain coverage.
        if {"per_dataset", "alpha"} & set(band["mask_flags"]):
            coverage &= q[f"mask_{band['index']}"][qregion] > 0
    decoded = decode_udm2(udm, coverage, "UDM2")
    known = decoded["quality_known"]
    result["known"] = int(np.count_nonzero(known))
    result["clear"] = int(np.count_nonzero(decoded["clear"]))
    for field, bands in {"snow": (2,), "shadow": (3,),
                         "haze": (4, 5), "cloud": (6,), "unusable": (8,)}.items():
        marked = np.zeros_like(known)
        for band in bands:
            marked |= udm[band - 1] > 0
        result[field] = int(np.count_nonzero(marked & known))
    return result


def audit_quad_plan(*, root: Path, plan: dict, research_polygons: Path, report: Path) -> list[dict]:
    from rasterio.transform import Affine
    from rasterio.warp import transform_geom
    from shapely.geometry import shape
    from shapely.ops import unary_union

    features = _read_feature_geometries(research_polygons)
    legacy = [{**entry, "archive_format": "legacy"} for entry in active_components(root)]
    b0 = [{**entry, "archive_format": "b0", "metadata_path": entry["manifest_path"]}
          for entry in active_representations(root)]
    active = {(entry["series_id"], entry["mosaic_id"], entry["quad_id"], entry["component"]): entry
              for entry in legacy + b0}
    groups = defaultdict(list)
    for member in plan["memberships"]:
        groups[(member["plot_id"], member["month"])].append(member)
    rows = []
    for (plot_id, month), members in sorted(groups.items()):
        if plot_id not in features:
            raise ValueError(f"No research polygon for {plot_id}")
        totals = defaultdict(int)
        footprints = []
        missing_image = missing_quality = mismatch = legacy_udm = False
        committed_quad_count = quality_quad_count = 0
        for member in members:
            key = (plan["series_id"], member["mosaic_id"], member["quad_id"])
            image = active.get((*key, "image"))
            quality = active.get((*key, "udm2"))
            legacy_udm |= (*key, "legacy_udm") in active
            if image is None:
                missing_image = True
                continue
            committed_quad_count += 1
            if quality is None:
                missing_quality = True
            else:
                quality_quad_count += 1
            measures = _measure_quad(root, image, quality, features[plot_id])
            mismatch |= bool(measures.get("incompatible_quality_grid") or measures.get("unknown_quality_schema"))
            for field, value in measures.items():
                if field not in {"incompatible_quality_grid", "unknown_quality_schema"}:
                    totals[field] += value
            info = json.loads((root / image["metadata_path"]).read_text(encoding="utf-8"))["header"]
            affine = Affine(*info["transform"])
            corners = [affine * (x, y) for x, y in ((0, 0), (info["width"], 0),
                                                     (info["width"], info["height"]), (0, info["height"]))]
            native_poly = {"type": "Polygon", "coordinates": [[*corners, corners[0]]]}
            footprints.append(shape(transform_geom(info["crs_wkt"], "EPSG:6933", native_poly)))
        plot_area = shape(transform_geom("EPSG:4326", "EPSG:6933", features[plot_id]))
        coverage = plot_area.intersection(unary_union(footprints)).area / plot_area.area if footprints else 0.0
        known = totals["known"]
        valid = totals["valid"]
        status = ("missing_image_or_udm2" if missing_image else
                  "legacy_udm_no_udm2" if missing_quality and legacy_udm else
                  "missing_image_or_udm2" if missing_quality else
                  "incompatible_quality_grid" if mismatch else
                  "no_valid_plot_pixels" if not valid else
                  "partial_quality" if known < valid else "audited")
        row = {"plot_id": plot_id, "month": month, "series_id": plan["series_id"],
               "mosaic_ids": ";".join(sorted({m["mosaic_id"] for m in members})),
               "quad_ids": ";".join(sorted({m["quad_id"] for m in members})),
               "status": status, "coverage_fraction": round(min(1.0, coverage), 6),
               "quality_known_fraction": round(known / valid, 6) if valid else None,
               "valid_pixels": valid, "quality_known_pixels": known,
               "method_version": "native_pixel_center_v1",
               "image_committed": committed_quad_count > 0,
               "image_integrity_status": "committed" if committed_quad_count else "missing",
               "udm2_present": quality_quad_count > 0,
               "quality_reason": ("missing_image" if missing_image else
                                  "legacy_udm_no_udm2" if missing_quality and legacy_udm else
                                  "missing_udm2" if missing_quality else
                                  "incompatible_quality_grid" if mismatch else
                                  "no_valid_plot_pixels" if not valid else "ok"),
               "expected_quad_count": len(members),
               "committed_quad_count": committed_quad_count,
               "quality_quad_count": quality_quad_count}
        for field, total in (("clear", "clear"), ("cloud", "cloud"),
                             ("cloud_shadow", "shadow"), ("haze", "haze"),
                             ("snow", "snow"), ("unusable", "unusable")):
            row[field + "_fraction"] = (round(totals[total] / known, 6)
                                       if known and status in {"audited", "partial_quality"} else None)
        rows.append(row)
    report.parent.mkdir(parents=True, exist_ok=True)
    with report.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return rows
