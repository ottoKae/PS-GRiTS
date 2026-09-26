"""Offline, snapshot-pinned plans for immutable Scene observation/tile cubes."""

from __future__ import annotations

import json
import math
import re
from importlib.metadata import version
from pathlib import Path, PureWindowsPath

from .cube import _source_header, _store_lock
from .resource_guard import BudgetExceeded, ensure_free_space
from .scene_archive import _atomic_json, file_sha256, utc_now
from .scene_index import _archive_path, read_snapshot
from .scene_products import digest, grid_identity, pixel_xy, profile_config
from .scene_quality import load_research_polygons
from .scene_reader import _utc, validate_target_grid


FORMAT = "psgrits-scene-cube-plan"


def software_versions() -> dict:
    import pyproj
    import rasterio
    return {**{name: version(name) for name in ("rasterio", "numpy", "pyproj", "shapely", "pyarrow", "zarr")},
            "gdal": rasterio.__gdal_version__, "proj": pyproj.proj_version_str}


def _json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_safe(item) for item in value]
    return value


def read_source_header(path: Path, band_names=()) -> dict:
    """Preserve actual TIFF semantics; default TIFF scale=1 is not an SR conversion."""
    import rasterio
    with rasterio.open(path) as src:
        if src.driver != "GTiff" or len(src.files) != 1 or Path(src.files[0]).resolve() != Path(path).resolve():
            raise ValueError("Scene cubes require self-contained GeoTIFFs; external masks/auxiliary files must be archived explicitly")
        header = _source_header(src)
        # GDAL generates these virtual names using the live absolute filename.
        header["tag_namespaces"].pop("DERIVED_SUBDATASETS", None)
        if not src.crs or src.width < 1 or src.height < 1:
            raise ValueError(f"Source raster lacks a usable grid: {path}")
        if not math.isfinite(src.transform.determinant) or src.transform.determinant == 0:
            raise ValueError("Source raster transform must be finite and invertible")
        for index, band in enumerate(header["bands"]):
            band["unit"] = src.units[index]
            if band_names:
                if len(band_names) != src.count:
                    raise ValueError("Actual image band count differs from product profile")
                band["band_name"] = band_names[index]
    return _json_safe(header)


def normalize_grid_spec(spec: dict) -> dict:
    """Fix a regional UTM family or one exact, north-up target geobox."""
    from rasterio.crs import CRS
    kind = spec.get("kind")
    if kind == "utm":
        crs = CRS.from_user_input(spec["crs"])
        epsg = crs.to_epsg()
        if epsg not in {*range(32601, 32661), *range(32701, 32761)}:
            raise ValueError("UTM grids require explicit EPSG:32601..32660 or EPSG:32701..32760")
        resolution, size = float(spec.get("resolution", 3)), spec.get("tile_size", 2048)
        origin = list(map(float, spec.get("origin", [0, 0])))
        if (not math.isfinite(resolution) or resolution <= 0 or type(size) is not int
                or not 1 <= size <= 16384 or len(origin) != 2
                or not all(math.isfinite(value) for value in origin)):
            raise ValueError("UTM resolution/origin must be finite and tile_size must be 1..16384")
        result = {"kind": kind, "crs": crs.to_wkt(), "resolution": resolution,
                  "tile_size": size, "origin": origin}
    elif kind == "explicit":
        grid = validate_target_grid(spec)
        a, b, _, d, e, _ = grid["transform"]
        if b != 0 or d != 0 or a <= 0 or e >= 0:
            raise ValueError("Scene cube targets must be north-up, without rotated or flipped axes")
        result = {"kind": kind, **grid, **({"basemap_reference": spec["basemap_reference"]}
                                         if "basemap_reference" in spec else {})}
    else:
        raise ValueError("Grid kind must be 'utm' or 'explicit'")
    if "grid_contract_version" not in spec:
        return result  # Legacy plans retain their original identities and admission contract.
    if spec["grid_contract_version"] != 2:
        raise ValueError("Unsupported grid contract version")
    from pyproj import CRS as PyCRS
    crs = PyCRS.from_user_input(result["crs"])
    purpose = "analysis" if kind == "utm" else ("comparison" if "basemap_reference" in result else "experimental")
    if spec.get("purpose", purpose) != purpose:
        raise ValueError("UTM is analysis; explicit grids are experimental or verified Basemap comparison")
    area = PyCRS.from_epsg(crs.to_epsg()).area_of_use if crs.to_epsg() is not None else crs.area_of_use
    bounds = list(area.bounds) if area else None
    applicability = {"crs_area_of_use_wgs84": bounds, "status": {
        "analysis": "registered-utm", "comparison": "verified-basemap-geobox",
        "experimental": "experimental-geobox"}[purpose]}
    ownership = {"pixel_interpretation": "area", "axis_order": "always_xy",
                 "tile_edges": "x=[left,right),y=(bottom,top]", "halo_pixels": 0}
    if kind == "utm":
        epsg = crs.to_epsg()
        zone = epsg % 100
        west, east = -180 + (zone - 1) * 6, -180 + zone * 6
        north = epsg < 32700
        applicability.update(utm_zone=zone, hemisphere="north" if north else "south",
                             bounds_wgs84=[west, 0 if north else -80, east, 84 if north else 0],
                             excluded_regions_wgs84=[[3, 56, 12, 64], [0, 72, 42, 84]],
                             exceptions_policy="reject-Norway-Svalbard-routing-regions")
        ownership.update(domain="fixed-utm-domain-intersect-core", longitude_edges="west-inclusive-east-exclusive-except-180",
                         equator_owner="north", outside_domain="context-only-exclude-from-statistics")
    else:
        ownership.update(domain="explicit-geobox", metric_area="not-certified")
    result.update(grid_contract_version=2, purpose=purpose, applicability=applicability, ownership=ownership)
    return result


def prepare_grid_spec(grid_spec: dict | None = None, *, basemap_root: Path | None = None,
                      basemap_representation_id: str | None = None) -> dict:
    """The shared planning/download boundary: only a verified archive certifies a Quad."""
    if basemap_root is not None or basemap_representation_id is not None:
        from .basemap_archive import records, verify_record
        if basemap_root is None or not basemap_representation_id:
            raise ValueError("Basemap targets require both root and representation ID")
        matches = [row for row in records(basemap_root) if row["representation_id"] == basemap_representation_id]
        if len(matches) != 1:
            raise ValueError("Exact Basemap representation not found")
        row = matches[0]
        verify_record(basemap_root, row)
        header = row["header"]
        verified = {"kind": "explicit", "crs": header["crs_wkt"], "transform": header["transform"],
                    "width": header["width"], "height": header["height"], "basemap_reference": {
                        name: row[name] for name in ("product_id", "quad_id", "representation_id", "metadata_sha256")}}
        normalized = normalize_grid_spec({**verified, "grid_contract_version": 2})
        if grid_spec is not None and normalize_grid_spec({**grid_spec, "grid_contract_version": 2}) != normalized:
            raise ValueError("Supplied grid differs from the verified Basemap geobox")
        return normalized
    if grid_spec is None:
        raise ValueError("An explicit target grid is required")
    if "basemap_reference" in grid_spec:
        raise ValueError("basemap_reference requires verification using the Basemap archive root and representation ID")
    return normalize_grid_spec({**grid_spec, "grid_contract_version": 2})


def preflight_grid(grid_spec: dict, geometries) -> dict:
    """Check complete WGS84 AOIs before downloads; sampled scales are not error bounds."""
    from pyproj import Proj, Transformer
    from shapely.geometry import Point, box
    spec = normalize_grid_spec(grid_spec)
    if spec.get("grid_contract_version") != 2:
        raise ValueError("New requests require grid contract version 2")
    samples, count = [], 0
    for geom in geometries:
        count += 1
        if geom.is_empty or not geom.is_valid or geom.geom_type not in {"Polygon", "MultiPolygon"}:
            raise ValueError("AOIs must be valid nonempty regional WGS84 polygons")
        left, bottom, right, top = geom.bounds
        if (not all(map(math.isfinite, geom.bounds)) or left < -180 or right > 180
                or bottom < -90 or top > 90 or right - left > 180):
            raise ValueError("AOIs must be regional WGS84 polygons; split antimeridian regions explicitly")
        if spec["kind"] == "utm":
            domain = spec["applicability"]["bounds_wgs84"]
            if bottom < -80 or top > 84:
                raise ValueError("UTM latitude domain is -80..84; polar regions require a separate grid")
            if not box(*domain).covers(geom):
                raise ValueError("Complete AOI exceeds the selected UTM longitude zone or hemisphere; split into registered regions")
            if any(geom.intersection(box(*bounds)).area > 0 for bounds in spec["applicability"]["excluded_regions_wgs84"]):
                raise ValueError("Norway/Svalbard UTM routing exceptions require an explicit regional policy; automatic routing is not implemented")
        # Fixed-size boundary and interior samples keep preflight bounded even for detailed parcels.
        points = [geom.boundary.interpolate(i / 16, normalized=True) for i in range(16)]
        points.append(geom.representative_point())
        points.extend(point for x in range(1, 5) for y in range(1, 5)
                      if geom.covers(point := Point(left + (right - left) * x / 5, bottom + (top - bottom) * y / 5)))
        if spec["kind"] == "utm":
            projection = Proj(spec["crs"])
            for point in points:
                factors = projection.get_factors(point.x, point.y)
                values = [factors.meridional_scale, factors.parallel_scale, factors.areal_scale]
                if not all(map(math.isfinite, values)):
                    raise ValueError("Non-finite projection scale in the requested AOI")
                samples.append({"longitude": point.x, "latitude": point.y, "meridional_scale": values[0],
                                "parallel_scale": values[1], "areal_scale": values[2]})
        _project_geometry(geom.segmentize(0.01), "EPSG:4326", spec["crs"])
    if not count:
        raise ValueError("Grid admission requires at least one complete AOI")
    transformer = Transformer.from_crs("EPSG:4326", spec["crs"], always_xy=True)
    return {"contract_version": 2, "purpose": spec["purpose"], "aoi_count": count,
            "reason": {"analysis": "fixed regional UTM; full AOIs admitted to its registered domain",
                       "comparison": "exact verified Basemap geobox; metric analysis is not certified",
                       "experimental": "custom geobox; metric analysis and area are not certified"}[spec["purpose"]],
            "applicability": spec["applicability"], "scale_samples": samples,
            "sampling_note": "finite boundary/interior samples, not a rigorous regional distortion bound; no accuracy acceptance threshold asserted",
            "aoi_transform": {"definition": transformer.definition, "description": transformer.description,
                              "accuracy_metres": transformer.accuracy if transformer.accuracy >= 0 else None,
                              "engine": "pyproj; source raster warp uses GDAL"}}


def tile_address(x: float, y: float, spec: dict) -> tuple[int, int]:
    """Pixel-edge ownership is x=[left,right), y=(bottom,top], including negatives."""
    length = spec["resolution"] * spec["tile_size"]
    ox, oy = spec["origin"]
    if not all(math.isfinite(value) for value in (x, y, length)):
        raise ValueError("Tile coordinates and span must be finite")
    return math.floor((x - ox) / length), math.ceil((y - oy) / length) - 1


def _grid(spec: dict, column: int = 0, row: int = 0) -> dict:
    if spec["kind"] == "utm":
        resolution, size = spec["resolution"], spec["tile_size"]
        length, (ox, oy) = resolution * size, spec["origin"]
        values = {"crs": spec["crs"], "transform": [resolution, 0, ox + column * length,
                   0, -resolution, oy + (row + 1) * length], "width": size, "height": size}
        tile_id = f"{column}_{row}"
    else:
        values = {key: spec[key] for key in ("crs", "transform", "width", "height")}
        tile_id = "explicit"
    values = validate_target_grid(values)
    identifier = grid_identity(values["crs"], values["transform"], values["width"], values["height"])
    family = {key: value for key, value in spec.items() if key != "basemap_reference"}
    return {**values, "grid_family_id": digest(family), "tile_id": tile_id, "target_grid_id": identifier,
            **({"grid_spec": spec} if spec.get("grid_contract_version") == 2 else {})}


def _grid_polygon(grid: dict):
    from shapely.geometry import Polygon
    return Polygon([pixel_xy(grid["transform"], row, col) for row, col in
                    ((0, 0), (0, grid["width"]), (grid["height"], grid["width"]),
                     (grid["height"], 0))])


def grid_tiles(spec: dict, geometry, *, max_tiles: int = 10000) -> list[dict]:
    """Select positive-area intersections in the target CRS, never an AOI-derived origin."""
    spec = normalize_grid_spec(spec)
    if geometry.is_empty:
        return []
    if not geometry.is_valid or not all(math.isfinite(value) for value in geometry.bounds):
        raise ValueError("Target geometry is invalid or non-finite")
    if spec["kind"] == "explicit":
        grid = _grid(spec)
        return [grid] if geometry.intersection(_grid_polygon(grid)).area > 0 else []
    left, bottom, right, top = geometry.bounds
    x0, y0 = tile_address(left, bottom, spec)
    x1, y1 = tile_address(right, top, spec)
    # Include the boundary candidates and discard zero-area touches below.
    if (x1 - x0 + 1) * (y1 - y0 + 1) > max_tiles * 4:
        raise BudgetExceeded("AOI tile bounding range exceeds the candidate budget; use a smaller region")
    result = []
    for column in range(x0, x1 + 1):
        for row in range(y0, y1 + 1):
            grid = _grid(spec, column, row)
            if geometry.intersection(_grid_polygon(grid)).area > 0:
                result.append(grid)
                if len(result) > max_tiles:
                    raise BudgetExceeded("Scene cube tile count exceeds max_slices")
    return result


def cube_product_id(source: dict, grid: dict, processing: dict) -> str:
    schema = [{name: band.get(name) for name in
               ("index", "band_name", "dtype", "nodata", "scale", "offset", "unit")}
              for band in source["header"]["bands"]]
    return digest({"profile": source["profile"], "bands": schema,
                   "instrument_policy": "separate-known-instrument-or-explicit-unknown",
                   "instrument": source.get("instrument"), "grid_family_id": grid["grid_family_id"],
                   "udm_version": source["udm_version"],
                   "processing": processing})


def slice_identity(source: dict, grid: dict, processing: dict) -> str:
    return digest({"source_observation_id": source["observation_id"],
                   "source_sha256": {role: asset["source_sha256"] for role, asset in source["assets"].items()},
                   "target_grid_id": grid["target_grid_id"],
                   "cube_product_id": cube_product_id(source, grid, processing)})


def _estimated_slice_bytes(source: dict, grid: dict, chunk_size: int) -> int:
    import numpy as np
    header = source["header"]
    pixels = grid["width"] * grid["height"]
    raw_bytes = pixels * (sum(np.dtype(band["dtype"]).itemsize for band in header["bands"])
                          + header["count"] + 8 + 2)
    chunks = math.ceil(grid["width"] / chunk_size) * math.ceil(grid["height"] / chunk_size)
    # ponytail: conservative raw-size estimate plus metadata allowance; writer also enforces actual bytes.
    return raw_bytes * 2 + chunks * (header["count"] * 2 + 10) * 2048 + 65536


def validate_cube_plan(plan: dict) -> None:
    """Verify identities before interpreting paths or writing immutable stores."""
    json.dumps(plan, allow_nan=False)
    body = {key: value for key, value in plan.items() if key not in {"plan_id", "created_utc"}}
    if (plan.get("format") != FORMAT or plan.get("schema_version") not in {1, 2}
            or plan.get("plan_id") != digest(body)):
        raise ValueError("Scene cube plan format or content identity mismatch")
    _utc(plan["created_utc"])
    if (not re.fullmatch(r"[a-f0-9]{20}", plan["source_plan_id"])
            or not re.fullmatch(r"[a-f0-9]{64}", plan["source_snapshot_sha256"])
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", plan["source_snapshot"])
            or plan["source_snapshot"].endswith(".writing")):
        raise ValueError("Unsafe source snapshot or plan identity")
    spec = normalize_grid_spec(plan["grid_spec"])
    if spec != plan["grid_spec"]:
        raise ValueError("Scene cube plan contains a noncanonical grid specification")
    if plan["schema_version"] == 2:
        if spec.get("grid_contract_version") != 2:
            raise ValueError("New cube plans require grid admission contract version 2")
        selection = plan["source_selection"]
        if (selection["mode"] not in {"complete-plan", "observation-subset"}
                or selection["observation_ids"] != sorted(set(selection["observation_ids"]))
                or set(selection["observation_ids"]) != set(plan["sources"])):
            raise ValueError("Source observation selection differs from frozen sources")
        from shapely.geometry import shape
        checked = preflight_grid(spec, (shape(item) for item in plan["preflight"]["aois_wgs84"].values()))
        if any(plan["preflight"].get(key) != checked[key] for key in ("contract_version", "purpose", "aoi_count", "applicability")):
            raise ValueError("Grid admission summary differs from its target contract")
    elif "grid_contract_version" in spec:
        raise ValueError("Legacy plans cannot claim a new grid admission contract")
    processing = plan["processing"]
    if (processing.get("resampling") != "nearest" or processing.get("quality_policy") != "clear-only"
            or processing.get("algorithm_version") != 1 or type(processing.get("chunk_size")) is not int
            or not 1 <= processing["chunk_size"] <= 2048):
        raise ValueError("Unsupported Scene cube processing policy")
    budget = plan["budget"]
    if (type(budget.get("max_output_bytes")) is not int or budget["max_output_bytes"] < 1
            or type(budget.get("max_slices")) is not int or budget["max_slices"] < 1
            or not math.isfinite(budget["min_free_gib"]) or budget["min_free_gib"] < 0
            or type(budget.get("estimated_output_bytes")) is not int
            or not 0 < budget["estimated_output_bytes"] <= budget["max_output_bytes"]):
        raise ValueError("Invalid Scene cube resource budget")
    for identifier, source in plan["sources"].items():
        if source["observation_id"] != identifier or not re.fullmatch(r"[a-f0-9]{64}", identifier):
            raise ValueError("Invalid source observation identity")
        if _utc(source["acquired_utc"]).isoformat().replace("+00:00", "Z") != source["acquired_utc"]:
            raise ValueError("Source acquisition must be canonical UTC")
        config = profile_config(source["profile"])
        if set(source["assets"]) != set(config["required_roles"]):
            raise ValueError("Source assets do not match the selected profile")
        if source["udm_version"] != ("UDM2" if "quality" in source["assets"] else None):
            raise ValueError("Unsupported or inconsistent source UDM interpretation")
        for role, asset in source["assets"].items():
            relative = asset["relative_path"]
            if (not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative
                    or Path(relative).is_absolute() or PureWindowsPath(relative).drive
                    or ".." in PureWindowsPath(relative).parts):
                raise ValueError("Unsafe source asset path")
            if (asset["role"] != role or asset["scene_key"] != source["scene_key"]
                    or asset["integrity_status"] != "verified"
                    or not re.fullmatch(r"[a-f0-9]{64}", asset["source_sha256"])):
                raise ValueError("Invalid source asset binding")
            asset_identity = {key: asset[key] for key in
                              ("scene_key", "role", "asset_type", "processing_id", "source_sha256")}
            if asset["asset_id"] != digest(asset_identity):
                raise ValueError("Source asset content identity mismatch")
            if role != "metadata" and asset["asset_type"] != config[f"{role}_asset_type"]:
                raise ValueError("Source asset type differs from its declared profile")
        identity = {key: source[key] for key in ("scene_key", "profile", "observation_processing_id")}
        identity["roles"] = sorted((role, asset["asset_id"]) for role, asset in source["assets"].items())
        if identifier != digest(identity):
            raise ValueError("Source observation content identity mismatch")
        for role, header in (("image", source["header"]), ("quality", source["quality_header"])):
            if header is None:
                if role in source["assets"]:
                    raise ValueError("Required source raster header is missing")
                continue
            expected_count = len(config["bands"]) if role == "image" else 8
            expected_dtype = "uint8" if role == "quality" or source["profile"] == "visual" else "uint16"
            if (header["count"] != expected_count or len(header["bands"]) != expected_count
                    or any(band["dtype"] != expected_dtype for band in header["bands"])
                    or [band["index"] for band in header["bands"]] != list(range(1, expected_count + 1))):
                raise ValueError("Source raster band count/dtype differs from its declared profile")
            if role == "image" and [band["band_name"] for band in header["bands"]] != list(config["bands"]):
                raise ValueError("Source raster band schema differs from its declared profile")
            asset = source["assets"][role]
            if (grid_identity(header["crs_wkt"], header["transform"], header["width"], header["height"]) != asset["grid_id"]
                    or header["count"] != asset["band_count"]):
                raise ValueError("Actual source raster header differs from the frozen asset grid")
    for identifier, grid in plan["grids"].items():
        address = (tuple(map(int, grid["tile_id"].split("_"))) if spec["kind"] == "utm" else (0, 0))
        if len(address) != 2 or grid != _grid(spec, *address) or identifier != grid["target_grid_id"]:
            raise ValueError("Scene cube target grid identity mismatch")
    ids, estimated = set(), 0
    for item in plan["slices"]:
        source = plan["sources"][item["source_observation_id"]]
        grid = plan["grids"][item["target_grid_id"]]
        if (item["slice_id"] != slice_identity(source, grid, processing)
                or item["cube_product_id"] != cube_product_id(source, grid, processing)
                or item["slice_id"] in ids):
            raise ValueError("Scene cube slice/product identity mismatch")
        ids.add(item["slice_id"])
        estimated += _estimated_slice_bytes(source, grid, processing["chunk_size"])
    if not ids or len(ids) > budget["max_slices"]:
        raise ValueError("Scene cube plan is empty or exceeds the slice budget")
    if estimated != budget["estimated_output_bytes"]:
        raise ValueError("Scene cube output estimate differs from its actual targets")
    if any(member["slice_id"] not in ids for member in plan["memberships"]):
        raise ValueError("Scene cube membership references an unknown slice")
    if plan["schema_version"] == 2:
        relations = [_source_grid_relation(plan["sources"][item["source_observation_id"]],
                                          plan["grids"][item["target_grid_id"]]) for item in plan["slices"]]
        if plan["preflight"]["source_target_relations"] != relations:
            raise ValueError("Source/target sampling relation differs from frozen raster grids")


def _project_geometry(geometry, src_crs, dst_crs):
    from pyproj import Transformer
    from shapely.ops import transform
    transformed = transform(Transformer.from_crs(src_crs, dst_crs, always_xy=True).transform, geometry)
    if transformed.is_empty or not transformed.is_valid or not all(map(math.isfinite, transformed.bounds)):
        raise ValueError("Geometry cannot be represented in the selected target CRS")
    return transformed


def _source_footprint(header: dict, target_crs):
    from shapely.geometry import Polygon
    # Densify raster edges before projection; corners alone can miss curved boundaries.
    corners = ((0, 0), (0, header["width"]), (header["height"], header["width"]),
               (header["height"], 0), (0, 0))
    points = [pixel_xy(header["transform"], r0 + (r1 - r0) * i / 32, c0 + (c1 - c0) * i / 32)
              for (r0, c0), (r1, c1) in zip(corners, corners[1:]) for i in range(32)]
    return _project_geometry(Polygon(points), header["crs_wkt"], target_crs)


def _source_grid_relation(source: dict, grid: dict) -> dict:
    from affine import Affine
    from rasterio.crs import CRS
    header = source["header"]
    source_transform, target_transform = header["transform"], grid["transform"]
    equivalent_crs = CRS.from_user_input(header["crs_wkt"]) == CRS.from_user_input(grid["crs"])
    basis_equal = equivalent_crs and all(math.isclose(source_transform[index], target_transform[index],
                                                      rel_tol=0, abs_tol=1e-9) for index in (0, 1, 3, 4))
    phase = list((~Affine(*source_transform)) * (target_transform[2], target_transform[5])) if equivalent_crs else None
    aligned = basis_equal and all(abs(value - round(value)) <= 1e-7 for value in phase)
    return {"source_observation_id": source["observation_id"], "target_grid_id": grid["target_grid_id"],
            "equivalent_crs": equivalent_crs, "same_pixel_basis": basis_equal,
            "source_pixel_basis": [source_transform[index] for index in (0, 1, 3, 4)],
            "target_pixel_basis": [target_transform[index] for index in (0, 1, 3, 4)],
            "target_origin_in_source_pixels": phase, "resampling_required": not aligned,
            "relation": "integer-aligned-overlap" if aligned else "resampled",
            "writer": "GDAL nearest warp; no direct-copy optimization"}


def _source_plan_memberships(source_root: Path, source_plan_id: str, manifest: dict, rows: dict):
    """Bind planning and execution to the same frozen selection and AOI bytes."""
    if source_plan_id not in manifest["plan_ids"]:
        raise ValueError("Source plan is not present in the frozen snapshot")
    original = json.loads(_archive_path(source_root, f"plans/{source_plan_id}/plan.json").read_text("utf-8"))
    if digest({k: v for k, v in original.items() if k not in {"plan_id", "created_utc"}})[:20] != source_plan_id:
        raise ValueError("Source plan content hash mismatch")
    aoi_path = _archive_path(source_root, f"inputs/{original['input_id']}/download_aois.geojson")
    if file_sha256(aoi_path) != original["source_hashes"]["aois"]:
        raise ValueError("Frozen source AOI hash mismatch")
    if json.loads(aoi_path.read_text("utf-8-sig")).get("crs") is not None:
        raise ValueError("Source AOIs must use RFC 7946 WGS84 GeoJSON without an alternate CRS member")
    polygons = load_research_polygons(aoi_path)
    members = [row for row in rows["memberships"] if row["plan_id"] == source_plan_id and row["selected"]]
    expected = [{"plan_id": source_plan_id, "candidate_snapshot_id": original["candidate_snapshot_id"], **row}
                for row in original["memberships"] if row["selected"]]
    if sorted(map(digest, members)) != sorted(map(digest, expected)):
        raise ValueError("Source plan memberships differ from the frozen snapshot")
    return members, polygons


def _slice_memberships(source_members, intersections, grid, identifier, source_plan_id):
    cell = _grid_polygon(grid)
    return [{**member, "source_plan_id": source_plan_id, "slice_id": identifier} for member in source_members
            if intersections[member["plot_id"]].intersection(cell).area > 0]


def build_cube_plan(*, source_root: Path, root: Path, source_plan_id: str, grid_spec: dict,
                    snapshot: str | None = None, chunk_size: int = 512,
                    max_output_bytes: int = 10 << 30, max_slices: int = 10000,
                    min_free_gib: float = 1, observation_ids: list[str] | None = None,
                    basemap_root: Path | None = None,
                    basemap_representation_id: str | None = None) -> tuple[dict, Path]:
    """Freeze local verified sources and exact targets without creating Planet orders."""
    from shapely.geometry import shape
    from shapely.ops import unary_union

    source_root, root = Path(source_root), Path(root)
    if root.resolve() == source_root.resolve():
        raise ValueError("Scene cube output must be separate from the raw source archive")
    from .scene_cube import _check_root
    _check_root(root)
    if (not isinstance(source_plan_id, str) or not re.fullmatch(r"[a-f0-9]{20}", source_plan_id)):
        raise ValueError("Invalid source plan ID")
    if (type(chunk_size) is not int or not 1 <= chunk_size <= 2048
            or type(max_output_bytes) is not int or max_output_bytes < 1
            or type(max_slices) is not int or max_slices < 1
            or not math.isfinite(min_free_gib) or min_free_gib < 0):
        raise ValueError("Invalid chunk size or Scene cube resource budget")
    spec = prepare_grid_spec(grid_spec, basemap_root=basemap_root,
                             basemap_representation_id=basemap_representation_id)
    frozen, manifest, rows = read_snapshot(source_root, snapshot)
    members, polygons = _source_plan_memberships(source_root, source_plan_id, manifest, rows)
    selected = {(row["scene_key"], row["profile"], row["observation_processing_id"]) for row in members}
    observations = [row for row in rows["observations"] if row["is_active"] and
                    (row["scene_key"], row["profile"], row["observation_processing_id"]) in selected]
    available = {(row["scene_key"], row["profile"], row["observation_processing_id"]) for row in observations}
    if observation_ids is None and available != selected:
        raise ValueError("Selected source observations are unavailable in this snapshot; finish the source download first")
    if observation_ids is not None:
        if (not isinstance(observation_ids, list) or not observation_ids
                or any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value) for value in observation_ids)
                or len(set(observation_ids)) != len(observation_ids)):
            raise ValueError("observation_ids must be a nonempty list of distinct observation identities")
        by_id = {row["observation_id"]: row for row in observations}
        if not set(observation_ids) <= by_id.keys():
            raise ValueError("Requested observation is not an active member of this source plan snapshot")
        observations = [by_id[identifier] for identifier in sorted(observation_ids)]
        selected = {(row["scene_key"], row["profile"], row["observation_processing_id"]) for row in observations}
        members = [row for row in members if (row["scene_key"], row["profile"], row["observation_processing_id"]) in selected]
    aois = {plot_id: polygons[plot_id]["geometry"] for plot_id in sorted({row["plot_id"] for row in members})}
    preflight = {**preflight_grid(spec, (shape(geom) for geom in aois.values())), "aois_wgs84": aois}
    projected = {}
    for plot_id, geometry in aois.items():
        geom = shape(geometry)
        projected[plot_id] = _project_geometry(geom.segmentize(0.01), "EPSG:4326", spec["crs"])
    assets = {row["asset_id"]: row for row in rows["assets"]}
    metadata = {(row["scene_key"], row["metadata_sha256"]): row for row in rows["scenes"]}
    processing = {"resampling": "nearest", "chunk_size": chunk_size, "quality_policy": "clear-only",
                  "algorithm_version": 1, "software": software_versions()}
    sources, grids, slices, memberships, estimated = {}, {}, [], [], 0
    for observation in sorted(observations, key=lambda row: row["observation_id"]):
        config = profile_config(observation["profile"])
        source_assets = {role: _json_safe(assets[observation[f"{role}_asset_id"]])
                         for role in config["required_roles"]}
        if observation["integrity_status"] != "verified" or any(
                asset["integrity_status"] != "verified" for asset in source_assets.values()):
            raise ValueError("Scene cube plans require verified observations and assets")
        for asset in source_assets.values():
            path = _archive_path(source_root, asset["relative_path"])
            if not path.is_file() or path.stat().st_size != asset["size_bytes"]:
                raise ValueError(f"Source asset is missing or has changed size: {asset['asset_id']}")
        header = read_source_header(_archive_path(source_root, source_assets["image"]["relative_path"]), config["bands"])
        quality = source_assets.get("quality")
        source = {"observation_id": observation["observation_id"], "scene_key": observation["scene_key"],
                  "profile": observation["profile"], "observation_processing_id": observation["observation_processing_id"],
                  "acquired_utc": _utc(observation["acquired_utc"]).isoformat().replace("+00:00", "Z"),
                  "assets": source_assets, "header": header,
                  "quality_header": read_source_header(_archive_path(source_root, quality["relative_path"])) if quality else None,
                  "udm_version": "UDM2" if quality and quality["asset_type"] == "ortho_udm2" else None,
                  "instrument": metadata.get((observation["scene_key"], source_assets["metadata"]["source_sha256"]), {}).get("instrument")}
        source_members = [row for row in members if (row["scene_key"], row["profile"], row["observation_processing_id"]) ==
                          (source["scene_key"], source["profile"], source["observation_processing_id"])]
        footprint = _source_footprint(header, spec["crs"])
        intersections = {member["plot_id"]: projected[member["plot_id"]].intersection(footprint)
                         for member in source_members}
        selected_grids = grid_tiles(spec, unary_union(list(intersections.values())), max_tiles=max_slices)
        if selected_grids:
            sources[source["observation_id"]] = source
        for grid in selected_grids:
            identifier = slice_identity(source, grid, processing)
            grids[grid["target_grid_id"]] = grid
            slices.append({"slice_id": identifier, "source_observation_id": source["observation_id"],
                           "target_grid_id": grid["target_grid_id"],
                           "cube_product_id": cube_product_id(source, grid, processing)})
            estimated += _estimated_slice_bytes(source, grid, chunk_size)
            if len(slices) > max_slices or estimated > max_output_bytes:
                raise BudgetExceeded("Scene cube plan exceeds max_slices or estimated output byte budget")
            memberships.extend(_slice_memberships(source_members, intersections, grid, identifier, source_plan_id))
    if not slices:
        raise ValueError("No positive-area intersection between selected sources, AOIs and target grid")
    if observation_ids is not None and set(sources) != set(observation_ids):
        raise ValueError("Every requested observation must intersect an AOI and the target grid")
    ensure_free_space(root, reserve_gib=min_free_gib, additional_bytes=estimated)
    slices.sort(key=lambda row: row["slice_id"])
    preflight["source_target_relations"] = [_source_grid_relation(sources[item["source_observation_id"]],
                                                               grids[item["target_grid_id"]]) for item in slices]
    body = {"format": FORMAT, "schema_version": 2, "source_archive_id": manifest["archive_id"],
            "source_snapshot": frozen.name, "source_snapshot_sha256": file_sha256(frozen / "snapshot.json"),
            "source_plan_id": source_plan_id, "grid_spec": spec, "processing": processing, "preflight": preflight,
            "source_selection": {"mode": "complete-plan" if observation_ids is None else "observation-subset",
                                 "observation_ids": sorted(sources)},
            "sources": sources, "grids": grids, "slices": slices,
            "memberships": sorted(memberships, key=digest),
            "budget": {"max_output_bytes": max_output_bytes, "max_slices": max_slices,
                       "min_free_gib": min_free_gib, "estimated_output_bytes": estimated}}
    plan = {**body, "plan_id": digest(body), "created_utc": utc_now()}
    validate_cube_plan(plan)
    path = root / "plans" / plan["plan_id"] / "plan.json"
    with _store_lock(root / "locks" / "plans.lock"):
        if path.exists():
            existing = json.loads(path.read_text("utf-8"))
            validate_cube_plan(existing)
            if {k: v for k, v in existing.items() if k not in {"plan_id", "created_utc"}} != body:
                raise FileExistsError(f"Conflicting immutable Scene cube plan: {path}")
            plan = existing
        else:
            _atomic_json(path, plan)
    return plan, path
