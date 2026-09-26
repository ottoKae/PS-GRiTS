"""Bounded polygon/pixel intersections and WGS84 horizontal map areas.

Geometry edges are straight in the supplied grid CRS. Callers explicitly
project their AOI first; this module never guesses its CRS or class meanings.
These are map areas, not terrain areas or sampling-error-corrected estimates.
"""

from __future__ import annotations

import math
from numbers import Integral

from .scene_reader import validate_target_grid


def area_weights(grid: dict, geometry, *, geometry_crs, window=None, owned_geometry=None,
                 max_pixels: int = 262144, edge_step_m: float = 1.0,
                 max_vertices: int = 1000000) -> dict:
    """Return m² per pixel of AOI ∩ ownership, plus full-AOI denominators.

    All geometries must already be in the grid CRS. ``window`` uses
    (col,row,width,height). A missing owned_geometry means ownership was not
    checked; it must not be presented as certified cross-zone statistics.
    ``fraction`` is the ellipsoidal intersection/full-pixel area ratio.
    """
    import numpy as np
    from affine import Affine
    from pyproj import CRS, Geod, Transformer
    from shapely import get_num_coordinates
    from shapely.geometry import box, shape
    from shapely.geometry.polygon import orient
    from shapely.ops import transform

    grid = validate_target_grid(grid)
    crs = CRS.from_user_input(grid["crs"])
    epsg = crs.to_epsg()
    if epsg not in {3857, *range(32601, 32661), *range(32701, 32761)}:
        raise ValueError("Area weights currently require WGS84 UTM or EPSG:3857")
    if not crs.equals(CRS.from_user_input(geometry_crs), ignore_axis_order=True):
        raise ValueError("Project geometry explicitly to the grid CRS before computing areas")
    a, b, c, d, e, f = grid["transform"]
    if b != 0 or d != 0 or a <= 0 or e >= 0:
        raise ValueError("Area weights require a north-up grid")
    if (not math.isfinite(edge_step_m) or edge_step_m <= 0
            or any(isinstance(v, bool) or not isinstance(v, Integral) or v < 1
                   for v in (max_pixels, max_vertices))):
        raise ValueError("Area budgets and edge_step_m must be positive")
    window = tuple(window) if window is not None else (0, 0, grid["width"], grid["height"])
    if (len(window) != 4 or any(isinstance(v, bool) or not isinstance(v, Integral) for v in window)
            or min(window[:2]) < 0 or min(window[2:]) < 1
            or window[0] + window[2] > grid["width"] or window[1] + window[3] > grid["height"]):
        raise ValueError("Area window must be inside the target grid")
    col, row, width, height = window
    if width * height > max_pixels:
        raise MemoryError("Area window exceeds max_pixels; use smaller windows")

    def polygon(value):
        geom = shape(value) if isinstance(value, dict) else value
        if get_num_coordinates(geom) > max_vertices:
            raise MemoryError("Area input exceeds max_vertices")
        if (geom.geom_type not in {"Polygon", "MultiPolygon"} or geom.is_empty or not geom.is_valid
                or not all(map(math.isfinite, geom.bounds))):
            raise ValueError("Area geometry must be a valid finite nonempty polygon")
        return geom

    requested = polygon(geometry)
    owned = polygon(owned_geometry) if owned_geometry is not None else None
    selected = requested.intersection(owned) if owned is not None else requested
    to_geo = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    geod = Geod(ellps="WGS84")

    def ground_area(geom, *, check_domain=True):
        if geom.is_empty or geom.area == 0:
            return 0.0
        if get_num_coordinates(geom) + math.ceil(geom.length / edge_step_m) > max_vertices:
            raise MemoryError("Area boundary densification exceeds max_vertices")
        if geom.geom_type != "Polygon":
            return math.fsum(ground_area(part, check_domain=check_domain) for part in geom.geoms)
        geographic = transform(lambda x, y, z=None: to_geo.transform(x, y, errcheck=True),
                               geom.segmentize(edge_step_m))
        west, south, east, north = geographic.bounds
        if east - west > 180 or south < -85 or north > 85:
            raise ValueError("Area geometry must be a regional polygon away from the date line/poles")
        if epsg != 3857 and check_domain:
            domain = CRS.from_epsg(epsg).area_of_use
            if (west < domain.west - 1e-9 or east > domain.east + 1e-9
                    or south < domain.south - 1e-9 or north > domain.north + 1e-9):
                raise ValueError("Area geometry is outside the selected UTM area of use")
        value = geod.geometry_area_perimeter(orient(geographic, sign=1.0))[0]
        if not math.isfinite(value) or value < 0:
            raise ValueError("Invalid ellipsoidal polygon area")
        return float(value)

    requested_area = ground_area(requested)
    owned_area = ground_area(selected)
    weights = np.zeros((height, width), dtype="float64")
    fraction = np.zeros_like(weights)
    affine = Affine(a, b, c, d, e, f)
    # ponytail: scalar intersections are a bounded reference for plot windows;
    # vectorize/cache only after real classification workloads show a bottleneck.
    for y in range(height):
        for x in range(width):
            left, top = affine * (col + x, row + y)
            right, bottom = affine * (col + x + 1, row + y + 1)
            cell = box(left, bottom, right, top)
            intersection = selected.intersection(cell)
            if intersection.area > 0:
                weights[y, x] = ground_area(intersection)
                # The ratio is in ground area, not the projected square metres.
                # A boundary pixel may extend outside the domain while its AOI
                # intersection is wholly inside; only the requested area owns it.
                fraction[y, x] = weights[y, x] / ground_area(cell, check_domain=False)
    return {"weights_m2": weights, "fraction": fraction, "grid": grid, "window": window,
            "requested_area_m2": requested_area, "owned_requested_area_m2": owned_area,
            "represented_area_m2": float(weights.sum()), "ownership_applied": owned is not None,
            "method": "WGS84 ellipsoid; densified projected polygon intersections",
            "edge_step_m": edge_step_m, "area_kind": "horizontal_map_area"}


def summarize_class_areas(weights: dict, classes, *, analysis_valid, class_values) -> dict:
    """Summarize one observation with mutually exclusive integer class labels.

    Valid imagery without a requested class label is unclassified_valid.
    Outside-window/ownership and invalid imagery remain in the AOI denominator.
    Do not sum full-AOI denominators from several windows or acquisition dates.
    """
    import numpy as np

    areas = np.asarray(weights["weights_m2"])
    labels = np.ma.asarray(classes)
    validity = np.ma.asarray(analysis_valid)
    valid = validity.filled(False)
    values = list(class_values)
    if (areas.ndim != 2 or labels.shape != areas.shape or valid.shape != areas.shape
            or valid.dtype != np.dtype(bool) or labels.dtype.kind not in "iu"
            or not np.isfinite(areas).all() or (areas < 0).any()):
        raise ValueError("Require matching 2D area/class/boolean validity arrays")
    if (len(set(values)) != len(values) or any(isinstance(v, bool) or not isinstance(v, Integral)
                                             for v in values)):
        raise ValueError("class_values must be distinct integer labels")
    requested = float(weights["requested_area_m2"])
    if not math.isfinite(requested) or requested < 0:
        raise ValueError("Invalid requested area")
    valid_area = float(areas[valid].sum())
    represented = float(areas.sum())
    tolerance = max(1e-3, requested * 1e-6)
    if represented > requested + tolerance:
        raise ValueError("Pixel areas exceed the AOI denominator; check ownership/overlap")
    classified = valid & ~np.ma.getmaskarray(labels)
    totals = {int(value): float(areas[classified & (labels.data == value)].sum()) for value in values}
    return {"requested_area_m2": requested, "valid_area_m2": valid_area,
            "unknown_area_m2": max(0.0, requested - valid_area),
            "class_area_m2": totals,
            "unclassified_valid_area_m2": max(0.0, valid_area - math.fsum(totals.values())),
            "represented_area_m2": represented,
            "outside_window_or_ownership_area_m2": max(0.0, requested - represented),
            "closure_residual_m2": requested - valid_area - max(0.0, requested - valid_area),
            "numerical_tolerance_m2": tolerance, "ownership_applied": weights["ownership_applied"],
            "area_kind": "horizontal_map_area", "method": weights["method"],
            "edge_step_m": weights["edge_step_m"]}
