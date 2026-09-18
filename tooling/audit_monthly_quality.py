"""Summarize plot-local UDM2 quality for verified Basemap orders.

This is a post-delivery audit: catalog metadata does not contain plot-local
cloud fractions. It never submits orders or deletes imagery.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom


FIELDS = (
    "mosaic_name", "order_id", "plot_pixels", "valid_pixels", "clear_fraction",
    "cloud_fraction", "cloud_shadow_fraction", "haze_fraction", "snow_fraction",
    "nonclear_fraction", "unusable_fraction", "cloud_over_threshold",
    "nonclear_over_threshold", "threshold", "status",
)


def plot_mask(dataset, geometry: dict) -> np.ndarray:
    projected = transform_geom("EPSG:4326", dataset.crs, geometry)
    return geometry_mask([projected], transform=dataset.transform,
                         out_shape=(dataset.height, dataset.width), invert=True)


def audit_order(root: Path, receipt: dict, request: dict, geometry: dict, threshold: float) -> dict:
    order_id = receipt["order_id"]
    mosaic_name = request["products"][0]["mosaic_name"]
    row = dict.fromkeys(FIELDS, "")
    row.update(mosaic_name=mosaic_name, order_id=order_id, threshold=threshold)
    manifest_path = root / "downloads" / order_id / "manifest.json"
    if not manifest_path.is_file():
        row["status"] = "missing_manifest"
        return row

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets = defaultdict(dict)
    for entry in manifest.get("files", []):
        annotations = entry.get("annotations") or {}
        quad_id = annotations.get("planet/quad_id")
        asset_type = annotations.get("planet/asset_type")
        if quad_id and asset_type in {"quad", "ortho_udm2"}:
            assets[quad_id][asset_type] = root / "downloads" / order_id / entry["path"]
    if not assets or any(set(pair) != {"quad", "ortho_udm2"} for pair in assets.values()):
        row["status"] = "missing_image_or_udm2"
        return row

    totals = defaultdict(int)
    for pair in assets.values():
        if any(not path.is_file() for path in pair.values()):
            row["status"] = "missing_image_or_udm2"
            return row
        with rasterio.open(pair["quad"]) as image, rasterio.open(pair["ortho_udm2"]) as udm:
            if (image.crs != udm.crs or image.transform != udm.transform or
                    image.width != udm.width or image.height != udm.height or
                    image.count < 4 or udm.count != 8):
                raise ValueError(f"Image/UDM2 grid mismatch in order {order_id}")
            inside = plot_mask(image, geometry)
            valid = inside & (image.read(image.count) > 0)
            totals["plot_pixels"] += int(np.count_nonzero(inside))
            totals["valid_pixels"] += int(np.count_nonzero(valid))
            for band, label in ((1, "clear"), (2, "snow"), (3, "cloud_shadow"),
                                (4, "haze"), (5, "heavy_haze"), (6, "cloud"),
                                (8, "unusable")):
                totals[label] += int(np.count_nonzero((udm.read(band) > 0) & valid))

    count = totals["valid_pixels"]
    row["plot_pixels"] = totals["plot_pixels"]
    row["valid_pixels"] = count
    if not count:
        row["status"] = "no_valid_plot_pixels"
        return row
    for label in ("clear", "cloud", "cloud_shadow", "snow", "unusable"):
        row[label + "_fraction"] = round(totals[label] / count, 6)
    row["haze_fraction"] = round((totals["haze"] + totals["heavy_haze"]) / count, 6)
    row["nonclear_fraction"] = round(1 - totals["clear"] / count, 6)
    row["cloud_over_threshold"] = str(totals["cloud"] / count > threshold).lower()
    row["nonclear_over_threshold"] = str(1 - totals["clear"] / count > threshold).lower()
    row["status"] = "audited"
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="PS-GRiTS output root")
    parser.add_argument("--research-polygon", type=Path, required=True, help="WGS84 GeoJSON research plot")
    parser.add_argument("--report", type=Path, required=True, help="CSV report path")
    parser.add_argument("--threshold", type=float, default=0.9, help="Strict greater-than fraction cutoff")
    parser.add_argument("--accepted-report", type=Path, help="CSV of months passing the selected threshold")
    parser.add_argument("--screen-metric", choices=("cloud", "nonclear"), default="cloud")
    args = parser.parse_args()
    if not 0 <= args.threshold <= 1:
        parser.error("--threshold must be between 0 and 1")
    collection = json.loads(args.research_polygon.read_text(encoding="utf-8"))
    if collection.get("type") != "FeatureCollection" or len(collection.get("features", [])) != 1:
        parser.error("--research-polygon must contain exactly one feature")
    geometry = collection["features"][0]["geometry"]
    rows = []
    for receipt_path in sorted((args.root / "requests").glob("*/receipt.json")):
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        request = json.loads((receipt_path.parent / "request.json").read_text(encoding="utf-8"))
        if request.get("source_type") == "basemaps" and receipt.get("state") == "verified":
            rows.append(audit_order(args.root, receipt, request, geometry, args.threshold))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda row: row["mosaic_name"]))
    print(f"Audited {len(rows)} verified Basemap orders: {args.report}")
    if args.accepted_report:
        flag = args.screen_metric + "_over_threshold"
        accepted = [row for row in rows if row["status"] == "audited" and row[flag] == "false"]
        args.accepted_report.parent.mkdir(parents=True, exist_ok=True)
        with args.accepted_report.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(sorted(accepted, key=lambda row: row["mosaic_name"]))
        print(f"Accepted {len(accepted)} months by {args.screen_metric} threshold: {args.accepted_report}")


if __name__ == "__main__":
    main()
