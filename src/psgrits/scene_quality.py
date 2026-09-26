"""Plot-local image coverage and UDM2 fractions for committed observations."""

from __future__ import annotations

import json
from pathlib import Path

from .scene_archive import SceneArchive, digest, utc_now
from .scene_reader import iter_scene_grid_windows


def decode_udm2(udm, coverage, version: str | None) -> dict:
    """Decode only documented UDM2 semantics; unknown quality never implies clear.

    The ``UDM2`` family designation permits semantics shared by 2.0 and 2.1,
    without guessing the precise minor version from acquisition time.
    """
    import numpy as np
    known = np.zeros(coverage.shape, dtype=bool)
    clear = known.copy()
    state = "missing" if udm is None else "unknown"
    canonical = {"UDM2": "UDM2", "UDM2.0": "UDM2.0", "UDM2.1": "UDM2.1",
                 "2.0": "UDM2.0", "2.1": "UDM2.1"}.get(version)
    if udm is not None and canonical:
        if udm.shape != (8, *coverage.shape) or udm.dtype != np.dtype("uint8"):
            raise ValueError("UDM2 requires eight aligned uint8 bands")
        classes = udm[:6]
        known = coverage & (classes <= 1).all(axis=0) & (classes.sum(axis=0) == 1)
        known &= (udm[6] <= 100) & ((udm[7] & 1) == 0)
        if canonical == "UDM2.1":
            known &= udm[4] == 0
        clear = known & (udm[0] == 1) & (udm[7] == 0)
        state = "family_common" if canonical == "UDM2" else "version_known"
    return {"quality_known": known, "clear": clear,
            "udm_version": (canonical or version) if udm is not None else None,
            "quality_state": state}


def load_research_polygons(path: Path) -> dict[str, dict]:
    """Read versioned research polygons, including valid interior rings."""
    collection = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if collection.get("type") != "FeatureCollection":
        raise ValueError("Research polygons must be a GeoJSON FeatureCollection")
    output = {}
    for feature in collection.get("features", []):
        properties = feature.get("properties") or {}
        plot_id = str(properties.get("plot_id", "")).strip()
        geometry = feature.get("geometry") or {}
        if not plot_id or plot_id in output:
            raise ValueError("Each research polygon must have a unique properties.plot_id")
        if geometry.get("type") not in {"Polygon", "MultiPolygon"} or not geometry.get("coordinates"):
            raise ValueError(f"{plot_id}: polygon or multipolygon required")
        polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
        if any(not polygon or any(len(ring) < 4 or ring[0] != ring[-1] for ring in polygon)
               for polygon in polygons):
            raise ValueError(f"{plot_id}: every exterior and interior ring must be closed")
        output[plot_id] = {"geometry": geometry, "properties": properties}
    return output


def audit_observation(*, archive: SceneArchive, input_id: str, plot_id: str,
                      geometry_version: str, observation: dict, geometry: dict,
                      geometry_crs: str, snapshot: str | None = None) -> dict:
    import numpy as np
    import rasterio
    from affine import Affine
    from rasterio.features import geometry_mask, geometry_window
    from rasterio.warp import transform_geom
    from rasterio.windows import Window, transform as window_transform
    image = observation["assets"]["image"]
    quality = observation["assets"].get("quality")
    if image["integrity_status"] != "verified" or (quality and quality["integrity_status"] != "verified"):
        raise ValueError("Quality audit requires verified source assets")
    image_path = archive.root / image["relative_path"]
    quality_path = archive.root / quality["relative_path"] if quality else None
    with rasterio.open(image_path) as source:
        native_geometry = transform_geom(geometry_crs, source.crs, geometry, precision=-1)
        # Include the entire requested AOI, even where the scene has no coverage.
        requested_window = geometry_window(source, [native_geometry], boundless=True)
        grid = {"crs": source.crs.to_wkt(), "transform": list(source.window_transform(requested_window))[:6],
                "width": int(requested_window.width), "height": int(requested_window.height)}
        indexes = list(range(1, source.count + 1))
        if quality_path:
            with rasterio.open(quality_path) as quality_source:
                if (quality_source.crs != source.crs or quality_source.transform != source.transform
                        or quality_source.shape != source.shape):
                    raise ValueError("Image and UDM2 grids differ (CRS, transform or shape)")
    version = quality.get("udm_version", "UDM2" if quality.get("asset_type") == "ortho_udm2" else None) \
        if quality else None
    requested = observed = classified = 0
    fractions = {name: None for name in ("clear", "cloud", "shadow", "haze", "snow", "unusable")}
    counts = dict.fromkeys(fractions, 0)
    state = "missing"
    for chunk in iter_scene_grid_windows(image_path, grid, indexes, quality_path=quality_path,
                                         udm_version=version):
        roi = geometry_mask([native_geometry], out_shape=chunk["values"].shape[1:],
                            transform=window_transform(Window(*chunk["window"]), Affine(*grid["transform"])),
                            invert=True)
        observed_mask = roi & chunk["band_valid"].all(axis=0)
        classified_mask = observed_mask & chunk["quality_known"]
        requested += int(roi.sum())
        observed += int(observed_mask.sum())
        classified += int(classified_mask.sum())
        state = chunk["quality_state"]
        version = chunk["udm_version"]
        udm = chunk["udm"]
        if udm is not None:
            counts["clear"] += int((chunk["clear"] & classified_mask).sum())
            for name, positions in {"snow": (1,), "shadow": (2,),
                                    "haze": (3, 4), "cloud": (5,), "unusable": (7,)}.items():
                counts[name] += int((np.any(udm[list(positions)] > 0, axis=0) & classified_mask).sum())
    if classified:
        fractions = {name: count / classified for name, count in counts.items()}
    reason = ("classified" if classified else "missing_udm2" if not quality else
              "unknown_udm_version" if state == "unknown" else "no_classified_pixels")
    quality_asset_id = quality["asset_id"] if quality else None
    qa_config_hash = digest({"method": "scene_udm2_v2", "requested_grid": "full_aoi_native_pixel_centers",
                            "validity": "all_image_bands", "udm_version": version,
                            "quality_state": state, "clear_requires_unusable_zero": True, "mapping": {
        "clear": [0], "snow": [1], "shadow": [2], "haze": [3, 4],
        "cloud": [5], "unusable": [7]}})
    qa_id = digest({"image_asset_id": image["asset_id"], "quality_asset_id": quality_asset_id or "missing",
                    "input_id": input_id, "plot_id": plot_id, "geometry_version": geometry_version,
                    "qa_config_hash": qa_config_hash})
    row = {"qa_id": qa_id, "input_id": input_id, "plot_id": plot_id,
           "geometry_version": geometry_version, "image_asset_id": image["asset_id"],
           "quality_asset_id": quality_asset_id, "image_committed": True,
           "image_integrity_status": image["integrity_status"],
           "udm2_present": quality is not None, "udm_version": version,
           "qa_config_hash": qa_config_hash, "requested_pixels": requested,
           "observed_pixels": observed, "classified_pixels": classified,
           "valid_coverage_fraction": observed / requested if requested else None,
           "quality_coverage_fraction": classified / requested if requested else None,
           **{f"{name}_fraction": value for name, value in fractions.items()},
           "quality_reason": reason, "computed_utc": utc_now()}
    with archive.connect() as db:
        db.execute("""INSERT OR REPLACE INTO quality (
                   qa_id,input_id,plot_id,geometry_version,image_asset_id,quality_asset_id,
                   image_committed,image_integrity_status,udm2_present,udm_version,qa_config_hash,
                   requested_pixels,observed_pixels,classified_pixels,valid_coverage_fraction,
                   quality_coverage_fraction,clear_fraction,cloud_fraction,shadow_fraction,haze_fraction,
                   snow_fraction,unusable_fraction,quality_reason,computed_utc)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   tuple(row[key] for key in ("qa_id", "input_id", "plot_id", "geometry_version",
                                             "image_asset_id", "quality_asset_id", "image_committed",
                                             "image_integrity_status", "udm2_present", "udm_version",
                                             "qa_config_hash", "requested_pixels",
                                             "observed_pixels", "classified_pixels", "valid_coverage_fraction",
                                             "quality_coverage_fraction", "clear_fraction", "cloud_fraction",
                                             "shadow_fraction", "haze_fraction", "snow_fraction",
                                             "unusable_fraction", "quality_reason", "computed_utc")))
    return row
