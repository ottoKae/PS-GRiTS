"""Snapshot-pinned, bounded window and batched-point reads from Scene cubes."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from numbers import Integral
from pathlib import Path

from .scene_archive import file_sha256
from .scene_index import _archive_path


def _utc(value: str | datetime) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if not isinstance(parsed, datetime) or parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Scene cube time bounds require an explicit timezone")
    return parsed.astimezone(timezone.utc)


def _integers(values, *, positive=False):
    result = list(values)
    if any(isinstance(value, bool) or not isinstance(value, Integral)
           or value < (1 if positive else 0) for value in result):
        raise ValueError("Pixel indexes must be integers with valid bounds")
    return [int(value) for value in result]


def _file_state(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino


class CubeReader:
    """Validate an immutable index once, retaining a pinned generation per instance.

    Query predicates reach Arrow before rows become Python objects. A changed index
    file invalidates this reader; reopen it to validate another generation. Chunk
    bytes are rechecked on each read. Returned values are raw DN, with explicit masks.
    """

    def __init__(self, root: Path, snapshot: str | None = None,
                 expected_manifest_sha256: str | None = None):
        import pyarrow.dataset as ds
        import pyarrow.parquet as pq
        from . import scene_cube

        self.root, self._cube = Path(root), scene_cube
        scene_cube._check_root(self.root)
        if snapshot is None:
            pointer = json.loads(_archive_path(self.root, "index/CURRENT.json").read_text(encoding="utf-8"))
            snapshot = pointer["generation"]
            pointer_hash = pointer["manifest_sha256"]
            if expected_manifest_sha256 and pointer_hash != expected_manifest_sha256:
                raise ValueError("Scene cube CURRENT differs from the requested manifest hash")
            expected_manifest_sha256 = pointer_hash
        if (not isinstance(snapshot, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", snapshot)
                or snapshot.endswith(".writing")):
            raise ValueError("Invalid Scene cube snapshot generation")
        self.generation = snapshot
        base = f"index/snapshots/{snapshot}"
        manifest_file = _archive_path(self.root, f"{base}/manifest.json")
        content = manifest_file.read_bytes()
        self.manifest_sha256 = hashlib.sha256(content).hexdigest()
        sidecar = _archive_path(self.root, f"{base}/manifest.sha256")
        sidecar_hash = sidecar.read_text(encoding="ascii").strip() if sidecar.exists() else None
        if not (expected_manifest_sha256 or sidecar_hash):
            raise ValueError("A pinned Scene cube snapshot requires a trusted manifest hash or sidecar")
        if any(value and value != self.manifest_sha256 for value in (expected_manifest_sha256, sidecar_hash)):
            raise ValueError("Scene cube manifest SHA256 mismatch")
        self.manifest = json.loads(content)
        if (self.manifest.get("format") != "psgrits-scene-cube-index"
                or self.manifest.get("schema_version") != 1 or self.manifest.get("generation") != snapshot
                or type(self.manifest.get("rows")) is not int or self.manifest["rows"] < 0):
            raise ValueError("Scene cube manifest format, generation or row count is invalid")
        self._parquet = _archive_path(self.root, f"{base}/slices.parquet")
        state = _file_state(self._parquet)
        if file_sha256(self._parquet) != self.manifest.get("parquet_sha256"):
            raise ValueError("Scene cube Parquet SHA256 mismatch")
        self._dataset = ds.dataset(self._parquet, format="parquet")
        if (not self._dataset.schema.equals(scene_cube.slices_schema(), check_metadata=False)
                or pq.ParquetFile(self._parquet).metadata.num_rows != self.manifest["rows"]):
            raise ValueError("Scene cube Parquet schema or row count mismatch")
        if _file_state(self._parquet) != state:
            raise ValueError("Scene cube index changed while opening")
        self._index_state = state

    def query(self, *, cube_product_id: str, target_grid_id: str, start: str | datetime,
              end: str | datetime, source_plan_id: str | None = None, plot_id: str | None = None,
              observation_ids: list[str] | None = None, max_records: int = 10000) -> list[dict]:
        """Select [start,end) observations, requiring explicit source revisions when ambiguous."""
        import pyarrow as pa
        import pyarrow.dataset as ds

        if not cube_product_id or not target_grid_id:
            raise ValueError("Specify one cube_product_id and target_grid_id")
        if isinstance(max_records, bool) or not isinstance(max_records, Integral) or max_records < 1:
            raise ValueError("max_records must be a positive integer")
        start, end = _utc(start), _utc(end)
        if start >= end:
            raise ValueError("Scene cube query requires start < end")
        if observation_ids is not None and (not observation_ids or any(
                not isinstance(value, str) or not value for value in observation_ids)):
            raise ValueError("observation_ids must be an explicit nonempty list")
        predicate = ((ds.field("cube_product_id") == cube_product_id)
                     & (ds.field("target_grid_id") == target_grid_id)
                     & (ds.field("acquired_utc") >= pa.scalar(start, type=pa.timestamp("us", tz="UTC")))
                     & (ds.field("acquired_utc") < pa.scalar(end, type=pa.timestamp("us", tz="UTC"))))
        if observation_ids is not None:
            predicate &= ds.field("source_observation_id").isin(observation_ids)
        rows = self._scan_rows(predicate, max_records, source_plan_id=source_plan_id, plot_id=plot_id)
        if observation_ids is not None and set(observation_ids) - {row["source_observation_id"] for row in rows}:
            raise ValueError("Requested observations are absent from the selected snapshot/query")
        if len({row["slice_id"] for row in rows}) != len(rows):
            raise ValueError("Duplicate slices in Scene cube snapshot")
        if len({row["source_observation_id"] for row in rows}) != len(rows):
            raise ValueError("Multiple slices for one observation and target grid")
        if observation_ids is None and len({row["scene_key"] for row in rows}) != len(rows):
            raise ValueError("Multiple revisions of a scene; explicitly select observation_ids")
        return sorted(rows, key=lambda row: (row["acquired_utc"], row["scene_key"], row["source_observation_id"]))

    def _scan_rows(self, predicate, max_records, *, source_plan_id=None, plot_id=None):
        """Read bounded, scalar-filtered index rows from this validated generation."""
        import pyarrow as pa

        if _file_state(self._parquet) != self._index_state:
            raise ValueError("Pinned Scene cube index changed; reopen the reader")
        rows = []
        membership = json.dumps([source_plan_id, plot_id], ensure_ascii=False, separators=(",", ":"))
        scanner = self._dataset.scanner(filter=predicate, batch_size=1024, batch_readahead=1,
                                        fragment_readahead=1, use_threads=False)
        for batch in scanner.to_batches():
            # Windows may lack IANA tzdata. This schema is explicitly UTC, so its
            # epoch counts need no timezone database to become aware Python values.
            time_index = batch.schema.get_field_index("acquired_utc")
            batch = batch.set_column(time_index, "acquired_utc", batch.column(time_index).cast(pa.timestamp("us")))
            # Arrow lacks list_contains; filter only each scalar-filtered batch.
            for row in batch.to_pylist():
                if ((source_plan_id is not None and source_plan_id not in row["source_plan_ids"])
                        or (plot_id is not None and plot_id not in row["plot_ids"])
                        or (source_plan_id is not None and plot_id is not None
                            and membership not in row["membership_keys"])):
                    continue
                if len(rows) == max_records:
                    raise MemoryError("Scene cube query exceeds max_records; narrow its time range")
                row["acquired_utc"] = row["acquired_utc"].replace(tzinfo=timezone.utc)
                rows.append(row)
        if _file_state(self._parquet) != self._index_state:
            raise ValueError("Pinned Scene cube index changed during query")
        return rows

    def _layout(self, records, bands):
        import numpy as np

        first = self._cube._open_segment(self.root, records[0]) if records else None
        automatic_bands = bands is None
        bands = _integers(bands if bands is not None else range(1, first[1]["image"].shape[1] + 1)
                          if first else [], positive=True)
        if (not bands and not (automatic_bands and not records)) or len(set(bands)) != len(bands):
            raise ValueError("bands must contain unique 1-based indexes")
        if first:
            metadata, group = first
            if max(bands) > group["image"].shape[1]:
                raise ValueError("Requested band is outside the Scene cube")
            dtype, grid = group["image"].dtype, metadata["grid"]
        else:
            # Empty storage is only a shape carrier. Result dtype=None explicitly
            # means unknown; no uint8/uint16 profile or grid is inferred.
            dtype, grid = np.dtype("uint8"), None
        return bands, first, np.dtype(dtype), grid

    def _segments(self, records, first, bands):
        # Basemap references are per-observation provenance, not part of spatial compatibility.
        spatial_keys = ("target_grid_id", "grid_family_id", "tile_id", "crs", "transform", "width", "height")
        for index, record in enumerate(records):
            metadata, group = first if index == 0 else self._cube._open_segment(self.root, record)
            if (any(metadata["grid"].get(key) != first[0]["grid"].get(key) for key in spatial_keys)
                    or group["image"].dtype != first[1]["image"].dtype
                    or group["image"].chunks != first[1]["image"].chunks):
                raise ValueError("Selected Scene cubes have incompatible grids, dtypes or chunks")
            if max(bands) > group["image"].shape[1]:
                raise ValueError("Requested band is outside the Scene cube")
            yield record, metadata, group

    def _arrays(self, record, metadata, group, window, bands):
        col, row, width, height = window
        variables = ["image", "band_valid", "quality_known", "clear"]
        self._cube._verify_chunks(_archive_path(self.root, record["store_path"]), metadata,
                                  variables, window, bands=bands)
        spatial = (slice(row, row + height), slice(col, col + width))
        indexes = [band - 1 for band in bands]
        return (group["image"].oindex[(0, indexes, *spatial)],
                group["band_valid"].oindex[(0, indexes, *spatial)],
                group["quality_known"][(0, *spatial)], group["clear"][(0, *spatial)])

    @staticmethod
    def _allocate(count, bands, shape, dtype, max_bytes, working_pixels, extra_bytes=0):
        import numpy as np

        pixels = math.prod(shape)
        estimate = (count * pixels * (bands * (dtype.itemsize + 2) + 2)
                    + working_pixels * (bands * (dtype.itemsize + 1) + 2) + extra_bytes)
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, Integral) or max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer")
        if estimate > max_bytes:
            raise MemoryError(f"Scene cube result and explicit work arrays require about {estimate} bytes")
        return (np.empty((count, bands, *shape), dtype=dtype),
                np.empty((count, bands, *shape), dtype=bool),
                np.empty((count, *shape), dtype=bool), np.empty((count, *shape), dtype=bool))

    def _result(self, arrays, records, grid, bands, quality_policy, **extra):
        import numpy as np

        if quality_policy not in {"clear-only", "observed"}:
            raise ValueError("quality_policy must be clear-only or observed")
        values, valid, known, clear = arrays
        mask = ~valid
        if quality_policy == "clear-only":
            for index in range(len(records)):
                mask[index] |= ~(known[index] & clear[index])[None, ...]
        return {"values": np.ma.array(values, mask=mask, copy=False), "band_valid": valid,
                "quality_known": known, "clear": clear, "quality_policy": quality_policy,
                "acquired_utc": [row["acquired_utc"] for row in records],
                "observation_ids": [row["source_observation_id"] for row in records],
                "records": records, "grid": grid, "bands": bands, "unit_mode": "dn",
                "dtype": str(values.dtype) if records else None,
                "snapshot": self.generation, "manifest_sha256": self.manifest_sha256, **extra}

    def read_window(self, *, window, bands=None, quality_policy="clear-only",
                    max_bytes=256 << 20, **query) -> dict:
        """Read values/masks shaped [observation,band,row,column]; bounds are pixel edges."""
        window = _integers(window)
        if len(window) != 4 or min(window[2:]) < 1:
            raise ValueError("window requires col,row,positive width,height")
        if quality_policy not in {"clear-only", "observed"}:
            raise ValueError("quality_policy must be clear-only or observed")
        records = self.query(**query)
        bands, first, dtype, grid = self._layout(records, bands)
        col, row, width, height = window
        if grid and (col + width > grid["width"] or row + height > grid["height"]):
            raise IndexError("Scene cube window is outside the target grid")
        arrays = self._allocate(len(records), len(bands), (height, width), dtype, max_bytes,
                                width * height if records else 0)
        for index, (record, metadata, group) in enumerate(self._segments(records, first, bands)):
            for destination, values in zip(arrays, self._arrays(record, metadata, group, window, bands)):
                destination[index] = values
        return self._result(arrays, records, grid, bands, quality_policy, window=tuple(window))

    @staticmethod
    def _utm_family(grid):
        """Prove a regular family from frozen v2 metadata or an exact legacy identity."""
        from .scene_cube_plan import _grid, normalize_grid_spec

        tile = grid.get("tile_id", "")
        if not re.fullmatch(r"-?\d+_-?\d+", tile):
            raise ValueError("Neighborhood reads require a proven UTM tile family, not an explicit geobox")
        column, row = map(int, tile.split("_"))
        spec = grid.get("grid_spec")
        if spec is None:
            a, b, c, d, e, f = grid["transform"]
            size = grid["width"]
            if b != 0 or d != 0 or a <= 0 or e != -a or grid["height"] != size:
                raise ValueError("Neighborhood reads require square north-up UTM tiles")
            spec = {"kind": "utm", "crs": grid["crs"], "resolution": a, "tile_size": size,
                    "origin": [c - column * size * a, f - (row + 1) * size * a]}
        if spec.get("kind") != "utm":
            raise ValueError("Neighborhood reads do not warp explicit or cross-zone grids")
        spec = normalize_grid_spec(spec)
        if _grid(spec, column, row) != grid:
            raise ValueError("Neighborhood UTM family does not match the frozen grid identity")
        return spec, column, row

    def read_neighborhood(self, *, window, halo_pixels, bands=None, quality_policy="clear-only",
                          max_bytes=256 << 20, **query) -> dict:
        """Read a central core plus same-observation neighboring UTM tiles, without warping.

        Core window lies inside the selected central tile. Returned core_window indexes
        the expanded result; neighbors never supply another scene/date/revision. Missing
        tile windows remain invalid with unknown quality. Source-plan/plot predicates
        select central observations; compatible neighbor context may come from another
        plan for that exact observation in this same frozen cube snapshot.
        """
        import pyarrow.dataset as ds
        from .scene_cube_plan import _grid
        from .scene_products import pixel_xy

        window = _integers(window)
        if len(window) != 4 or min(window[2:]) < 1:
            raise ValueError("window requires col,row,positive width,height")
        if isinstance(halo_pixels, bool) or not isinstance(halo_pixels, Integral) or halo_pixels < 0:
            raise ValueError("halo_pixels must be a nonnegative integer")
        if quality_policy not in {"clear-only", "observed"}:
            raise ValueError("quality_policy must be clear-only or observed")
        halo = int(halo_pixels)
        col, row, width, height = window
        records = self.query(**query)  # Preserve all central selection and revision checks.
        bands, first, dtype, central = self._layout(records, bands)
        out_width, out_height = width + 2 * halo, height + 2 * halo
        core = (halo, halo, width, height)
        if not records:
            arrays = self._allocate(0, len(bands), (out_height, out_width), dtype, max_bytes, 0)
            return self._result(arrays, records, None, bands, quality_policy, central_grid=None,
                                window=tuple(window), core_window=core, halo_pixels=halo, neighbor_status=[])
        spec, center_x, center_y = self._utm_family(central)
        size = spec["tile_size"]
        if col + width > size or row + height > size:
            raise IndexError("Neighborhood core window is outside the central tile")
        left, top = col - halo, row - halo
        right, bottom = left + out_width, top + out_height
        x_range = range(left // size, (right - 1) // size + 1)
        y_range = range(top // size, (bottom - 1) // size + 1)
        tile_count = ((right - 1) // size - left // size + 1) * ((bottom - 1) // size - top // size + 1)
        # ponytail: reserve bounded neighbor-record/status overhead; use a streaming
        # result interface only if requested neighborhoods outgrow the array budget.
        arrays = self._allocate(len(records), len(bands), (out_height, out_width), dtype, max_bytes,
                                min(size, out_width) * min(size, out_height),
                                extra_bytes=tile_count * (len(records) + 1) * 4096)
        for array in arrays:
            array.fill(0)  # Zero DN is never valid unless populated with the source mask.
        tiles = {}
        for dy in y_range:
            for dx in x_range:
                target = _grid(spec, center_x + dx, center_y - dy)  # Raster rows grow south.
                x0, y0 = max(left, dx * size), max(top, dy * size)
                x1, y1 = min(right, (dx + 1) * size), min(bottom, (dy + 1) * size)
                tiles[target["tile_id"]] = (target, (x0 - dx * size, y0 - dy * size, x1 - x0, y1 - y0),
                                             (x0 - left, y0 - top, x1 - x0, y1 - y0))
        centers = {record["source_observation_id"]: record for record in records}
        predicate = ((ds.field("cube_product_id") == query["cube_product_id"])
                     & (ds.field("grid_family_id") == central["grid_family_id"])
                     & ds.field("tile_id").isin(list(tiles))
                     & ds.field("source_observation_id").isin(list(centers)))
        neighbors = self._scan_rows(predicate, tile_count * len(records))
        by_key = {}
        for neighbor in neighbors:
            observation = neighbor["source_observation_id"]
            center = centers[observation]
            target = tiles[neighbor["tile_id"]][0]
            key = (observation, neighbor["tile_id"])
            if (key in by_key or neighbor["target_grid_id"] != target["target_grid_id"]
                    or any(neighbor[field] != center[field] for field in
                           ("scene_key", "profile", "source_archive_id", "source_image_sha256", "acquired_utc"))):
                raise ValueError("Neighbor slice conflicts with the selected observation or UTM family")
            by_key[key] = neighbor
        statuses = []
        for index, center in enumerate(records):
            if (center["grid_family_id"] != central["grid_family_id"]
                    or center["tile_id"] != central["tile_id"]):
                raise ValueError("Central observations have inconsistent UTM family identities")
            for tile_id, (target, source_window, destination_window) in tiles.items():
                neighbor = by_key.get((center["source_observation_id"], tile_id))
                status = {"source_observation_id": center["source_observation_id"], "tile_id": tile_id,
                          "target_grid_id": target["target_grid_id"], "window": destination_window,
                          "status": "missing", "slice_id": None, "observed_pixels": 0,
                          "quality_unknown_pixels": 0}
                if neighbor is not None:
                    metadata, group = first if neighbor["slice_id"] == records[0]["slice_id"] else (
                        self._cube._open_segment(self.root, neighbor))
                    if (metadata["grid"] != target or group["image"].dtype != dtype
                            or group["image"].shape[1] != first[1]["image"].shape[1]
                            or group["image"].chunks != first[1]["image"].chunks):
                        raise ValueError("Neighbor grid or band layout differs; cross-grid warping is not implicit")
                    values = self._arrays(neighbor, metadata, group, source_window, bands)
                    x, y, w, h = destination_window
                    for output, block in zip(arrays, values):
                        output[index, ..., y:y + h, x:x + w] = block
                    observed = values[1].any(axis=0)
                    status.update(status="available", slice_id=neighbor["slice_id"],
                                  observed_pixels=int(observed.sum()),
                                  quality_unknown_pixels=int((observed & ~values[2]).sum()))
                    del values, observed
                statuses.append(status)
        if _file_state(self._parquet) != self._index_state:
            raise ValueError("Pinned Scene cube index changed during neighborhood read")
        x, y = pixel_xy(central["transform"], top, left)
        a, b, _, d, e, _ = central["transform"]
        output_grid = {"crs": central["crs"], "transform": [a, b, x, d, e, y],
                       "width": out_width, "height": out_height}
        return self._result(arrays, records, output_grid, bands, quality_policy, central_grid=central,
                            window=tuple(window), core_window=core, halo_pixels=halo, neighbor_status=statuses)

    def read_points(self, *, points, point_crs="EPSG:4326", bands=None,
                    quality_policy="clear-only", max_bytes=256 << 20, **query) -> dict:
        """Read [observation,band,point], decoding each selected spatial chunk once per observation."""
        import numpy as np
        from affine import Affine
        from pyproj import Transformer

        if quality_policy not in {"clear-only", "observed"}:
            raise ValueError("quality_policy must be clear-only or observed")
        # Bound point-coordinate, integer-index and grouping work before conversion.
        # Codec internals and Arrow metadata are additional to this array budget.
        point_bytes = len(points) * 512
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, Integral) or max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer")
        if point_bytes > max_bytes:
            raise MemoryError("Point-coordinate and grouping work exceeds max_bytes")
        points = np.asarray(points, dtype="float64")
        if points.size == 0:
            points = points.reshape(0, 2)
        if points.ndim != 2 or points.shape[1] != 2 or not np.isfinite(points).all():
            raise ValueError("points must contain finite x,y pairs")
        records = self.query(**query)
        bands, first, dtype, grid = self._layout(records, bands)
        pixel_rows = pixel_cols = None
        groups = {}
        working_pixels = 0
        if grid:
            transformer = Transformer.from_crs(point_crs, grid.get("crs") or grid["crs_wkt"], always_xy=True)
            xs, ys = transformer.transform(points[:, 0], points[:, 1], errcheck=True)
            inverse = ~Affine(*grid["transform"])
            xs, ys = np.asarray(xs), np.asarray(ys)
            columns = inverse.a * xs + inverse.b * ys + inverse.c
            rows = inverse.d * xs + inverse.e * ys + inverse.f
            if not (np.isfinite(columns).all() and np.isfinite(rows).all()):
                raise ValueError("Point transformation produced non-finite pixel coordinates")
            if ((columns < 0) | (rows < 0) | (columns >= grid["width"]) | (rows >= grid["height"])).any():
                raise IndexError("Point is outside the half-open target grid")
            pixel_cols, pixel_rows = np.floor(columns).astype("int64"), np.floor(rows).astype("int64")
            chunk_h, chunk_w = first[1]["image"].chunks[-2:]
            for index, (col, row) in enumerate(zip(pixel_cols, pixel_rows)):
                groups.setdefault((int(col) // chunk_w, int(row) // chunk_h), []).append(index)
            working_pixels = min(chunk_h, grid["height"]) * min(chunk_w, grid["width"]) if groups else 0
        arrays = self._allocate(len(records), len(bands), (len(points),), dtype, max_bytes,
                                working_pixels, point_bytes)
        for obs_index, (record, metadata, group) in enumerate(self._segments(records, first, bands)):
            for (chunk_col, chunk_row), indexes in groups.items():
                col, row = chunk_col * chunk_w, chunk_row * chunk_h
                window = (col, row, min(chunk_w, grid["width"] - col), min(chunk_h, grid["height"] - row))
                selected = (pixel_rows[indexes] - row, pixel_cols[indexes] - col)
                image, valid, known, clear = self._arrays(record, metadata, group, window, bands)
                arrays[0][obs_index][:, indexes] = image[:, selected[0], selected[1]]
                arrays[1][obs_index][:, indexes] = valid[:, selected[0], selected[1]]
                arrays[2][obs_index, indexes] = known[selected]
                arrays[3][obs_index, indexes] = clear[selected]
                del image, valid, known, clear
        return self._result(arrays, records, grid, bands, quality_policy,
                            pixel_rows=pixel_rows, pixel_cols=pixel_cols, point_crs=point_crs)
