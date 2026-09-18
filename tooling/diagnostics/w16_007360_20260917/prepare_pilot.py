"""Freeze a single review polygon, square AOI, date window, and label provenance.

Run with a Python environment containing geopandas, shapely, and pyproj.
The source GeoPackage is opened read-only and is never modified.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import geopandas as gpd
from pyproj import Transformer
from shapely.geometry import Polygon, mapping
from shapely.ops import transform


def month_start(value: str) -> date:
    if len(value) != 7:
        raise ValueError(f"Expected YYYY-MM, received {value!r}")
    parsed = date.fromisoformat(value + "-01")
    if parsed.strftime("%Y-%m") != value:
        raise ValueError(f"Invalid month {value!r}")
    return parsed


def next_month(value: date) -> date:
    return date(value.year + (value.month == 12), 1 if value.month == 12 else value.month + 1, 1)


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def write_geojson(path: Path, geom, properties: dict) -> None:
    content = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": properties, "geometry": mapping(geom)}
    ]}
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def square_with_vertices(center_x: float, center_y: float, half_size_m: float, step_m: float = 100) -> Polygon:
    xmin, ymin = center_x - half_size_m, center_y - half_size_m
    xmax, ymax = center_x + half_size_m, center_y + half_size_m
    corners = [(xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax)]
    count = max(1, int((2 * half_size_m / step_m) + 0.999999))
    points = []
    for index in range(4):
        x0, y0 = corners[index]
        x1, y1 = corners[(index + 1) % 4]
        for part in range(count):
            t = part / count
            points.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    points.append(points[0])
    return Polygon(points)


def prepare(source: Path, output: Path, window_id: str, polygon_marker: str, half_size_km: float,
            start_month: str, end_month: str, user_label_month: str, user_label_role: str) -> dict:
    if half_size_km <= 0:
        raise ValueError("--half-size-km must be positive")
    first, last = month_start(start_month), month_start(end_month)
    month_start(user_label_month)
    if first > last:
        raise ValueError("Start month is after end month")
    frame = gpd.read_file(source)
    chosen = frame[(frame["window_id"].astype(str) == window_id) &
                   (frame["polygon_id"].astype(str).str.contains(polygon_marker, regex=False))]
    if len(chosen) != 1:
        raise ValueError(f"Expected one matching polygon; found {len(chosen)}")
    if frame.crs is None or not frame.crs.is_projected or frame.crs.axis_info[0].unit_name.lower() not in {"metre", "meter"}:
        raise ValueError("Source must use a metre-based projected CRS for the distance setting")
    source_row = chosen.iloc[0]
    polygon = source_row.geometry
    if polygon.is_empty or not polygon.is_valid:
        raise ValueError("Selected polygon must be nonempty and valid")
    center = polygon.centroid
    half_size_m = half_size_km * 1000
    square = square_with_vertices(center.x, center.y, half_size_m)
    if not square.covers(polygon):
        raise ValueError("The selected square does not fully contain the research polygon")
    to_wgs84 = Transformer.from_crs(frame.crs, "EPSG:4326", always_xy=True)
    research_geo = transform(to_wgs84.transform, polygon)
    download_geo = transform(to_wgs84.transform, square)
    plot_id = window_id + "_" + polygon_marker
    output.mkdir(parents=True, exist_ok=True)
    write_geojson(output / "research_polygon.geojson", research_geo, {
        "plot_id": plot_id, "window_id": window_id, "polygon_id": str(source_row["polygon_id"])
    })
    write_geojson(output / "download_aois.geojson", download_geo, {
        "plot_id": plot_id, "aoi_id": plot_id + "_square", "half_size_km": half_size_km,
        "source_crs": str(frame.crs), "center_method": "research_polygon_centroid",
    })
    end_date = next_month(last) - timedelta(days=1)
    write_csv(output / "time_windows.csv", ["window_id", "plot_id", "source_kind", "start_date", "end_date"], [
        {"window_id": f"{plot_id}_monthly_{start_month}_{end_month}", "plot_id": plot_id,
         "source_kind": "basemaps", "start_date": first.isoformat(), "end_date": end_date.isoformat()}
    ])
    write_csv(output / "truth_labels.csv", ["label_id", "plot_id", "month", "role", "source", "status"], [
        {"label_id": f"{plot_id}_original", "plot_id": plot_id, "month": str(source_row["ref_month"])[:7],
         "role": "existing_reference_month", "source": str(source), "status": "preserved_from_source"},
        {"label_id": f"{plot_id}_user_{user_label_month}", "plot_id": plot_id, "month": user_label_month,
         "role": user_label_role, "source": "user_instruction_2026-09-17", "status": "user_supplied"},
    ])
    months = []
    cursor = first
    while cursor <= last:
        months.append(cursor.strftime("%Y-%m"))
        cursor = next_month(cursor)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    metadata = {
        "plot_id": plot_id, "window_id": window_id, "polygon_id": str(source_row["polygon_id"]),
        "source_gpkg": str(source), "source_gpkg_sha256": source_hash,
        "research_crs": str(frame.crs), "research_area_ha": polygon.area / 10000,
        "centroid_projected_m": [center.x, center.y],
        "centroid_lonlat": list(to_wgs84.transform(center.x, center.y)),
        "square_half_size_m": half_size_m, "square_side_m": 2 * half_size_m,
        "square_area_km2": square.area / 1_000_000,
        "square_bounds_projected_m": list(square.bounds),
        "request_months": months,
        "selected_label_month": user_label_month, "selected_label_role": user_label_role,
        "existing_reference_month": str(source_row["ref_month"]),
        "research_geometry_within_square": True,
        "geometry_export_note": "Projected square edges densified every <=100 m before WGS84 conversion",
    }
    (output / "pilot_manifest.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--window-id", default="W16")
    parser.add_argument("--polygon-marker", default="007360")
    parser.add_argument("--half-size-km", type=float, default=2.0, help="Distance from polygon centroid to each square side")
    parser.add_argument("--start-month", default="2025-12")
    parser.add_argument("--end-month", default="2026-08")
    parser.add_argument("--user-label-month", default="2026-01")
    parser.add_argument("--user-label-role", default="meaning_pending", choices=("meaning_pending", "harvest_event_month", "review_imagery_month"))
    args = parser.parse_args()
    print(json.dumps(prepare(**vars(args)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
