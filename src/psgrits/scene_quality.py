"""Plot-local image coverage and UDM2 fractions for committed observations."""

from __future__ import annotations

import json
from pathlib import Path

from .scene_archive import SceneArchive, digest, utc_now
from .scene_reader import read_scene_window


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
    image = observation["assets"]["image"]
    quality = observation["assets"].get("quality")
    image_values, image_window = read_scene_window(archive.root, image["asset_id"], geometry, [1],
                                                   geometry_crs=geometry_crs, snapshot=snapshot)
    from affine import Affine
    from rasterio.features import geometry_mask
    from rasterio.warp import transform_geom
    native_geometry = transform_geom(geometry_crs, image_window["crs_wkt"], geometry, precision=-1)
    roi = geometry_mask([native_geometry], out_shape=image_values.shape[1:],
                        transform=Affine(*image_window["transform"]), invert=True)
    requested = int(roi.sum())
    nodata = image.get("nodata")
    observed_mask = roi.copy()
    if nodata is not None:
        observed_mask &= image_values[0] != nodata
    observed = int(observed_mask.sum())
    fractions = {name: None for name in ("clear", "cloud", "shadow", "haze", "snow", "unusable")}
    classified = 0
    reason = "missing_udm2"
    quality_asset_id = None
    if quality:
        quality_asset_id = quality["asset_id"]
        count = int(quality["band_count"])
        udm, quality_window = read_scene_window(archive.root, quality_asset_id, geometry,
                                                list(range(1, count + 1)), geometry_crs=geometry_crs,
                                                snapshot=snapshot)
        if udm.shape[1:] != observed_mask.shape:
            raise ValueError("Image and UDM2 windows differ")
        classified_mask = observed_mask & (np.any(udm != 0, axis=0))
        classified = int(classified_mask.sum())
        if classified:
            mapping = {"clear": (0,), "snow": (1,), "shadow": (2,), "haze": (3, 4),
                       "cloud": (5,), "unusable": (7,)}
            for name, indexes in mapping.items():
                usable_indexes = [index for index in indexes if index < count]
                if usable_indexes:
                    fractions[name] = float(np.any(udm[usable_indexes] > 0, axis=0)[classified_mask].mean())
            reason = "classified"
        else:
            reason = "no_classified_pixels"
    qa_config_hash = digest({"method": "scene_udm2_v1", "mapping": {
        "clear": [0], "snow": [1], "shadow": [2], "haze": [3, 4],
        "cloud": [5], "unusable": [7]}})
    qa_id = digest({"image_asset_id": image["asset_id"], "quality_asset_id": quality_asset_id or "missing",
                    "input_id": input_id, "plot_id": plot_id, "geometry_version": geometry_version,
                    "qa_config_hash": qa_config_hash})
    row = {"qa_id": qa_id, "input_id": input_id, "plot_id": plot_id,
           "geometry_version": geometry_version, "image_asset_id": image["asset_id"],
           "quality_asset_id": quality_asset_id, "image_committed": True,
           "image_integrity_status": image["integrity_status"],
           "udm2_present": quality is not None, "udm_version": "UDM2" if quality else None,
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
