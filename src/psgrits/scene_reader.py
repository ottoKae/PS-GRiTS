"""Snapshot-pinned PSScene TIFF resolution and window reads."""

from __future__ import annotations

from datetime import datetime, timezone
from contextlib import ExitStack
import math
from numbers import Integral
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
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Scene timestamps require an explicit UTC offset")
    return parsed.astimezone(timezone.utc)


def validate_target_grid(grid: dict) -> dict:
    """Normalize an explicit pixel-edge grid; never infer its origin or shape."""
    from affine import Affine
    from rasterio.crs import CRS
    required = {"crs", "transform", "width", "height"}
    if not required <= grid.keys() or len(grid["transform"]) != 6:
        raise ValueError("target_grid requires crs, six-value transform, width and height")
    if any(isinstance(grid[name], bool) or not isinstance(grid[name], Integral)
           or grid[name] < 1 for name in ("width", "height")):
        raise ValueError("Target width and height must be positive integers")
    coefficients = tuple(float(value) for value in grid["transform"])
    if not all(math.isfinite(value) for value in coefficients):
        raise ValueError("Target transform must be finite")
    transform = Affine(*coefficients)
    if not math.isfinite(transform.determinant) or transform.determinant == 0:
        raise ValueError("Target transform must be invertible")
    crs = CRS.from_user_input(grid["crs"])
    if not crs:
        raise ValueError("Target CRS must be defined")
    for col, row in ((0, 0), (grid["width"], 0), (0, grid["height"]),
                     (grid["width"], grid["height"])):
        if not all(math.isfinite(value) for value in transform * (col, row)):
            raise ValueError("Target grid extent is non-finite")
    return {"crs": crs.to_wkt(), "transform": list(coefficients),
            "width": int(grid["width"]), "height": int(grid["height"])}


def _bands(source, bands) -> list[int]:
    result = list(bands)
    if not result or len(result) != len(set(result)) or any(
        isinstance(band, bool) or not isinstance(band, Integral) or not 1 <= band <= source.count
        for band in result
    ):
        raise ValueError("Bands must be distinct, one-based raster band indexes")
    return result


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
    if start_utc >= end_utc:
        raise ValueError("Scene time range must have start < end")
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
                         "acquired_utc": _utc(acquired).isoformat().replace("+00:00", "Z"),
                         "assets": role_assets})
    return sorted(resolved, key=lambda row: (_utc(row["acquired_utc"]), row["observation_id"]))


def read_scene_window(root: Path, asset_id: str, geometry: dict, bands: list[int] | tuple[int, ...], *,
                      geometry_crs: str, snapshot: str | None = None,
                      masked: bool = False, boundless: bool = False, max_bytes: int = 256 << 20):
    """Read a native window; opt into masks and a full, potentially off-scene AOI."""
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
        indexes = _bands(source, bands)
        window = geometry_window(source, [native_geometry], pad_x=0, pad_y=0, boundless=boundless)
        import numpy as np
        bytes_per_pixel = sum(np.dtype(source.dtypes[index - 1]).itemsize + 1 for index in indexes)
        if window.width * window.height * bytes_per_pixel > max_bytes:
            raise MemoryError("Native window exceeds max_bytes; use bounded grid windows")
        values = source.read(indexes=indexes, window=window, boundless=boundless)
        if masked:
            validity = source.read_masks(indexes=indexes, window=window, boundless=boundless) > 0
            validity &= np.isfinite(values)
            values = np.ma.array(values, mask=~validity)
        transform = source.window_transform(window)
    return values, {"asset_id": asset_id, "snapshot": frozen.name,
                    "window": [int(window.col_off), int(window.row_off), int(window.width), int(window.height)],
                    "transform_encoding": "affine_a_b_c_d_e_f", "transform": list(transform)[:6],
                    "crs_wkt": asset["crs_wkt"]}


def _grid_chunk(source, grid: dict, window, indexes: list[int], *, quality: bool,
                max_source_bytes: int):
    """Warp a bounded source window and its real masks with identical nearest rules."""
    import numpy as np
    from affine import Affine
    from rasterio.enums import MaskFlags, Resampling
    from rasterio.warp import reproject, transform as transform_points
    from rasterio.windows import Window, transform as window_transform
    if source.crs is None:
        raise ValueError("Source raster requires a CRS")
    if (not all(math.isfinite(value) for value in tuple(source.transform)[:6])
            or not math.isfinite(source.transform.determinant) or not source.transform.determinant):
        raise ValueError("Source raster requires an invertible transform")
    dtypes = {source.dtypes[index - 1] for index in indexes}
    if len(dtypes) != 1:
        raise ValueError("Selected bands must share one dtype")
    shape = (len(indexes), int(window.height), int(window.width))
    dtype = np.dtype(next(iter(dtypes)))
    if math.prod(shape) * (dtype.itemsize + 1) > max_source_bytes:
        raise MemoryError("Target chunk exceeds max_source_bytes; reduce chunk_size")
    values = np.zeros(shape, dtype=dtype)
    valid = np.zeros(shape, dtype="uint8")
    target_transform = window_transform(window, Affine(*grid["transform"]))
    # Densify all edges before transforming; curved reprojection edges need more than corners.
    edge = np.linspace(0, 1, 33)
    points = [(fraction * window.width, row) for fraction in edge for row in (0, window.height)]
    points += [(col, fraction * window.height) for fraction in edge for col in (0, window.width)]
    xs, ys = zip(*(target_transform * point for point in points))
    xs, ys = transform_points(grid["crs"], source.crs, xs, ys)
    pixels = [~source.transform * point for point in zip(xs, ys)]
    if not all(math.isfinite(value) for point in pixels for value in point):
        raise ValueError("Target window cannot be transformed into the source CRS")
    cols, rows = zip(*pixels)
    left, top = max(0, math.floor(min(cols)) - 2), max(0, math.floor(min(rows)) - 2)
    right = min(source.width, math.ceil(max(cols)) + 2)
    bottom = min(source.height, math.ceil(max(rows)) + 2)
    if right <= left or bottom <= top:
        return values, valid.astype(bool)
    native = Window(left, top, right - left, bottom - top)
    if native.width * native.height * len(indexes) * (values.dtype.itemsize + 1) > max_source_bytes:
        raise MemoryError("Reprojection source window exceeds max_source_bytes; reduce chunk_size")
    raw = source.read(indexes=indexes, window=native)
    masks = source.read_masks(indexes=indexes, window=native)
    if quality:
        # A zero UDM category is valid. Ignore nodata-derived masks, retain explicit coverage masks.
        for position, index in enumerate(indexes):
            flags = source.mask_flag_enums[index - 1]
            if MaskFlags.per_dataset not in flags and MaskFlags.alpha not in flags:
                masks[position].fill(255)
    else:
        masks[~np.isfinite(raw)] = 0
    parameters = dict(src_transform=source.window_transform(native), src_crs=source.crs,
                      dst_transform=target_transform, dst_crs=grid["crs"],
                      resampling=Resampling.nearest, num_threads=1, warp_mem_limit=64)
    # Arrays deliberately carry no implicit nodata: values and validity remain separate.
    reproject(raw, values, **parameters)
    reproject(masks, valid, **parameters)
    return values, valid > 0


def iter_scene_grid_windows(image_path: Path, target_grid: dict, bands, *,
                            quality_path: Path | None = None, udm_version: str | None = None,
                            chunk_size: int = 512, max_source_bytes: int = 128 << 20):
    """Yield bounded nearest-DN windows with per-band validity and separate UDM quality.

    ``window`` is (column, row, width, height). ``values`` and ``band_valid`` have
    band,y,x dimensions. UDM is preserved raw; ``quality_known`` and ``clear`` are
    independent y,x arrays. Missing/unknown quality never becomes clear. Callers
    bind and verify source file hashes; this reader does not mutate source assets.
    """
    import numpy as np
    import rasterio
    from rasterio.windows import Window
    from .scene_quality import decode_udm2
    grid = validate_target_grid(target_grid)
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, Integral) or chunk_size < 1:
        raise ValueError("chunk_size must be a positive integer")
    if max_source_bytes < 1:
        raise ValueError("max_source_bytes must be positive")
    with ExitStack() as stack:
        stack.enter_context(rasterio.Env(GDAL_CACHEMAX=64 << 20))
        source = stack.enter_context(rasterio.open(image_path))
        indexes = _bands(source, bands)
        quality = stack.enter_context(rasterio.open(quality_path)) if quality_path else None
        if quality and (quality.count != 8 or set(quality.dtypes) != {"uint8"}):
            raise ValueError("UDM2 requires eight uint8 bands")
        for row in range(0, grid["height"], chunk_size):
            for col in range(0, grid["width"], chunk_size):
                window = Window(col, row, min(chunk_size, grid["width"] - col),
                                min(chunk_size, grid["height"] - row))
                values, validity = _grid_chunk(source, grid, window, indexes, quality=False,
                                               max_source_bytes=max_source_bytes)
                udm = None
                coverage = np.zeros(values.shape[1:], dtype=bool)
                if quality:
                    udm, quality_masks = _grid_chunk(quality, grid, window, list(range(1, 9)),
                                                     quality=True, max_source_bytes=max_source_bytes)
                    coverage = quality_masks.all(axis=0)
                decoded = decode_udm2(udm, coverage, udm_version)
                yield {"window": (col, row, int(window.width), int(window.height)),
                       "values": values, "band_valid": validity, "udm": udm, **decoded}


def read_scene_timeseries(root: Path, plot_id: str, start: str, end: str,
                          bands: list[int] | tuple[int, ...], target_grid: dict, profile: str = "sr8", *,
                          plan_id: str, input_id: str, geometry_version: str,
                          snapshot: str | None = None, quality_policy: str = "clear-only",
                          max_bytes: int = 256 << 20, chunk_size: int = 512,
                          resampling: str = "nearest"):
    """Return a bounded-size masked DN stack and per-observation provenance.

    Correctness change from the prototype: nearest preserves integer DN, and the
    default clear-only mask excludes invalid, cloudy and unknown-quality pixels.
    ``valid-only`` retains cloudy pixels but still excludes source nodata/masks.
    The return pair is unchanged; the first item is now a NumPy MaskedArray.
    ``max_bytes`` bounds the output data+mask; warp/GDAL buffers are additional.
    """
    import numpy as np
    import rasterio
    if quality_policy not in {"clear-only", "valid-only"}:
        raise ValueError("quality_policy must be clear-only or valid-only")
    if resampling != "nearest":
        raise ValueError("Scientific Scene stacks currently support nearest only")
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")
    target_grid = validate_target_grid(target_grid)
    resolved = resolve_scene_assets(root, plot_id, start, end, profile, plan_id=plan_id,
                                    input_id=input_id, geometry_version=geometry_version, snapshot=snapshot)
    indexes = list(bands)
    if not indexes or len(indexes) != len(set(indexes)) or any(
        isinstance(index, bool) or not isinstance(index, Integral) or index < 1 for index in indexes
    ):
        raise ValueError("Bands must be distinct, positive one-based indexes")
    dtype = None
    for observation in resolved:
        asset = observation["assets"]["image"]
        with rasterio.open(Path(root) / asset["relative_path"]) as source:
            _bands(source, indexes)
            dtypes = {np.dtype(source.dtypes[index - 1]) for index in indexes}
            if len(dtypes) != 1 or (dtype is not None and dtype not in dtypes):
                raise ValueError("Scene stack bands and observations must share one dtype")
            dtype = dtypes.pop()
    dtype = dtype or np.dtype("uint16")
    shape = (len(resolved), len(indexes), target_grid["height"], target_grid["width"])
    if math.prod(shape) * (dtype.itemsize + 1) > max_bytes:
        raise MemoryError("Scene stack exceeds max_bytes; use iter_scene_grid_windows")
    values, mask = np.empty(shape, dtype=dtype), np.ones(shape, dtype=bool)
    provenance = []
    for slot, observation in enumerate(resolved):
        asset = observation["assets"]["image"]
        quality = observation["assets"].get("quality")
        version = quality.get("udm_version", "UDM2" if quality.get("asset_type") == "ortho_udm2" else None) \
            if quality else None
        quality_state = "missing"
        for chunk in iter_scene_grid_windows(Path(root) / asset["relative_path"], target_grid, indexes,
                                             quality_path=Path(root) / quality["relative_path"] if quality else None,
                                             udm_version=version, chunk_size=chunk_size):
            col, row, width, height = chunk["window"]
            valid = chunk["band_valid"]
            if quality_policy == "clear-only":
                valid = valid & chunk["clear"][None, :, :]
            values[slot, :, row:row + height, col:col + width] = chunk["values"]
            mask[slot, :, row:row + height, col:col + width] = ~valid
            quality_state, version = chunk["quality_state"], chunk["udm_version"]
        provenance.append({"observation_id": observation["observation_id"],
                           "acquired_utc": observation["acquired_utc"],
                           "source_asset_id": asset["asset_id"], "resampling": "nearest",
                           "quality_asset_id": quality["asset_id"] if quality else None,
                           "quality_state": quality_state, "udm_version": version,
                           "quality_policy": quality_policy, "scale_applied": False,
                           "snapshot": observation["snapshot"]})
    return np.ma.array(values, mask=mask, copy=False), provenance
