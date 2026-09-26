"""Reproduce design arithmetic; no Planet data, I/O timings, or downloads.

Run with the repository environment (requires existing pyproj dependency).
This is a research calculation, not a cube implementation or I/O benchmark.
"""
from __future__ import annotations

import json
import math

import pyproj
from pyproj import Geod, Transformer


def point_read_cost(time_chunk: int, spatial_chunk: int) -> dict:
    """Whole decoded chunks, cold cache, 128 observations, 8 uint16 bands."""
    observations, bands, bytes_per_value = 128, 8, 2
    chunks = math.ceil(observations / time_chunk) * bands
    decoded = chunks * time_chunk * spatial_chunk**2 * bytes_per_value
    useful = observations * bands * bytes_per_value
    return {"chunk_t_y_x": [time_chunk, spatial_chunk, spatial_chunk],
            "logical_chunks": chunks, "decoded_mib": decoded / 2**20,
            "returned_bytes": useful, "amplification": decoded / useful}


def cell_area(crs: str, lon: float, lat: float, size: float) -> dict:
    """Area of an illustrative cell centered at lon/lat, not a registered tile.

    Inverse-projected corners joined by geodesics approximate these tiny cells.
    This is not terrain surface area or polygon-boundary fractional coverage.
    """
    forward = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    inverse = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    x, y = forward.transform(lon, lat)
    half = size / 2
    xs = [x-half, x+half, x+half, x-half]
    ys = [y-half, y-half, y+half, y+half]
    lons, lats = inverse.transform(xs, ys)
    area, _ = Geod(ellps="WGS84").polygon_area_perimeter(lons, lats)
    ground = abs(area)
    return {"crs": crs, "lon": lon, "lat": lat,
            "projected_pixel_size_m": size, "projected_area_m2": size**2,
            "ellipsoid_area_m2": ground,
            "projected_over_ground": size**2 / ground}


def main() -> None:
    costs = [point_read_cost(t, s) for t, s in [(1, 512), (8, 64), (16, 64), (16, 32)]]
    assert costs[0]["decoded_mib"] == 512 and costs[0]["returned_bytes"] == 2048
    assert costs[1]["decoded_mib"] == costs[2]["decoded_mib"] == 8
    assert costs[2]["logical_chunks"] < costs[1]["logical_chunks"]
    mercator = [cell_area("EPSG:3857", 0, lat, 4.77) for lat in (0, 30, 45, 60)]
    utm = [cell_area("EPSG:32632", lon, 30, 3) for lon in (9, 12)]
    assert 3.9 < mercator[-1]["projected_over_ground"] < 4.1
    assert all(abs(row["ellipsoid_area_m2"] - 9) < 0.05 for row in utm)
    print(json.dumps({"kind": "analytic_cost_and_coordinate_examples_not_benchmark",
                      "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str,
                      "point_read": costs, "web_mercator_cells": mercator,
                      "utm_cells": utm}, indent=2))


if __name__ == "__main__":
    main()
