"""Snapshot-pinned PSScene TIFF resolution and window reads."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .scene_index import current_snapshot


def _read_rows(snapshot: Path, table: str) -> list[dict]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("Scenes readers require the 'scenes' optional dependencies") from exc
    return pq.read_table(snapshot / f"{table}.parquet").to_pylist()


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(timezone.utc)


def resolve_scene_assets(root: Path, plot_id: str, start: str, end: str, profile: str = "sr8", *,
                         plan_id: str, input_id: str, geometry_version: str,
                         snapshot: str | None = None) -> list[dict]:
    """Resolve active observations selected by one frozen plan."""
    frozen = current_snapshot(Path(root), snapshot)
    memberships = _read_rows(frozen, "memberships")
    selected = {(row["scene_key"], row["observation_processing_id"]) for row in memberships
                if row["plan_id"] == plan_id and row["input_id"] == input_id
                and row["plot_id"] == plot_id and row["geometry_version"] == geometry_version
                and row["profile"] == profile and row["selected"]}
    observations = [row for row in _read_rows(frozen, "observations")
                    if (row["scene_key"], row["observation_processing_id"]) in selected
                    and row["profile"] == profile and row["is_active"]]
    assets = {row["asset_id"]: row for row in _read_rows(frozen, "assets")}
    start_utc, end_utc = _utc(start), _utc(end)
    resolved = []
    for observation in observations:
        acquired = observation.get("acquired_utc")
        if not acquired or not start_utc <= _utc(acquired) < end_utc:
            continue
        role_ids = {"image": observation["image_asset_id"], "quality": observation.get("quality_asset_id"),
                    "xml": observation.get("xml_asset_id"), "metadata": observation["metadata_asset_id"]}
        role_assets = {role: assets[asset_id] for role, asset_id in role_ids.items() if asset_id}
        resolved.append({"snapshot": frozen.name, "plan_id": plan_id,
                         "observation_id": observation["observation_id"],
                         "scene_key": observation["scene_key"], "profile": profile,
                         "acquired_utc": acquired, "assets": role_assets})
    return sorted(resolved, key=lambda row: (row["acquired_utc"], row["observation_id"]))


def read_scene_window(root: Path, asset_id: str, geometry: dict, bands: list[int] | tuple[int, ...], *,
                      geometry_crs: str, snapshot: str | None = None):
    """Read the minimal native-grid window intersecting a geometry."""
    frozen = current_snapshot(Path(root), snapshot)
    rows = [row for row in _read_rows(frozen, "assets") if row["asset_id"] == asset_id]
    if len(rows) != 1 or rows[0]["integrity_status"] != "verified":
        raise KeyError(f"Verified asset not found in snapshot: {asset_id}")
    asset = rows[0]
    if not asset.get("transform_encoding"):
        raise ValueError("Asset is not a georeferenced raster")
    if asset["transform_encoding"] != "affine_a_b_c_d_e_f":
        raise ValueError(f"Unknown transform encoding: {asset['transform_encoding']}")
    import rasterio
    from rasterio.features import geometry_window
    from rasterio.warp import transform_geom
    path = Path(root) / asset["relative_path"]
    with rasterio.open(path) as source:
        native_geometry = transform_geom(geometry_crs, source.crs, geometry, precision=-1)
        window = geometry_window(source, [native_geometry], pad_x=0, pad_y=0)
        values = source.read(indexes=list(bands), window=window)
        transform = source.window_transform(window)
    return values, {"asset_id": asset_id, "snapshot": frozen.name,
                    "window": [int(window.col_off), int(window.row_off), int(window.width), int(window.height)],
                    "transform_encoding": "affine_a_b_c_d_e_f", "transform": list(transform)[:6],
                    "crs_wkt": asset["crs_wkt"]}


def read_scene_timeseries(root: Path, plot_id: str, start: str, end: str,
                          bands: list[int] | tuple[int, ...], target_grid: dict, profile: str = "sr8", *,
                          plan_id: str, input_id: str, geometry_version: str,
                          snapshot: str | None = None):
    """Read selected observations onto an explicitly supplied target grid."""
    import numpy as np
    import rasterio
    from affine import Affine
    from rasterio.vrt import WarpedVRT
    from rasterio.enums import Resampling
    resolved = resolve_scene_assets(root, plot_id, start, end, profile, plan_id=plan_id,
                                    input_id=input_id, geometry_version=geometry_version, snapshot=snapshot)
    required = {"crs", "transform", "width", "height"}
    if not required <= target_grid.keys() or len(target_grid["transform"]) != 6:
        raise ValueError("target_grid requires crs, six-value transform, width and height")
    arrays, provenance = [], []
    for observation in resolved:
        asset = observation["assets"]["image"]
        with rasterio.open(Path(root) / asset["relative_path"]) as source:
            with WarpedVRT(source, crs=target_grid["crs"], transform=Affine(*target_grid["transform"]),
                           width=int(target_grid["width"]), height=int(target_grid["height"]),
                           resampling=Resampling.bilinear) as vrt:
                arrays.append(vrt.read(indexes=list(bands)))
        provenance.append({"observation_id": observation["observation_id"],
                           "acquired_utc": observation["acquired_utc"],
                           "source_asset_id": asset["asset_id"], "resampling": "bilinear"})
    shape = (0, len(bands), int(target_grid["height"]), int(target_grid["width"]))
    return (np.stack(arrays) if arrays else np.empty(shape), provenance)
