"""Product-isolated, immutable native-grid Basemap Zarr observations.

The legacy monthly B0 archive remains a separate format. Each source revision is
one length-one Zarr segment; a small SQLite ledger publishes Parquet snapshots.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .core import write_json
from .cube import _digest, _fill_raster, _source_grid, _source_header, _store_lock


FORMAT = {"format": "psgrits-basemap-native-segments", "schema_version": 1}


def _band_schema_id(header: dict) -> str:
    fields = ("index", "dtype", "description", "colorinterp", "mask_flags", "nodata", "scale", "offset", "unit")
    return _digest([{field: band[field] for field in fields} for band in header["bands"]])[:16]


def _source_time_key(value) -> tuple:
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant.utcoffset() is not None:
            return (False, instant.astimezone(timezone.utc))
    except (AttributeError, TypeError, ValueError, OverflowError):
        pass
    return (True, datetime.max.replace(tzinfo=timezone.utc))


def _catalog_validation(product: dict, header: dict) -> dict:
    """Check only unambiguous catalog specifications against the delivered raster."""
    from rasterio.crs import CRS
    from rasterio.errors import CRSError

    metadata = product.get("mosaic_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    aliases = {name: name for name in ("uint8", "int8", "uint16", "int16", "uint32", "int32",
                                      "uint64", "int64", "float32", "float64", "complex64", "complex128")}
    aliases.update(byte="uint8", cfloat32="complex64", cfloat64="complex128")
    datatype = metadata.get("datatype")
    expected_dtype = aliases.get(datatype.strip().lower()) if isinstance(datatype, str) else None
    dtypes = [band["dtype"] for band in header["bands"]]
    if expected_dtype and any(dtype != expected_dtype for dtype in dtypes):
        raise ValueError(f"Catalog datatype contradicts delivered GeoTIFF: {datatype!r} versus {dtypes}")
    result = {"datatype": {"status": "verified" if expected_dtype else "unknown",
                           "catalog": datatype, "source": dtypes}}
    coordinate_system = metadata.get("coordinate_system")
    try:
        expected_crs = CRS.from_user_input(coordinate_system) if coordinate_system is not None else None
    except (CRSError, TypeError, ValueError):
        expected_crs = None
    if expected_crs and expected_crs != CRS.from_wkt(header["crs_wkt"]):
        raise ValueError("Catalog coordinate_system contradicts delivered GeoTIFF CRS")
    result["coordinate_system"] = {"status": "verified" if expected_crs else "unknown",
                                   "catalog": coordinate_system, "source": header["crs_wkt"]}
    grid = metadata.get("grid")
    quad_size = grid.get("quad_size") if isinstance(grid, dict) else None
    # Planet Basemaps Technical Specification, Table 7: square quad size in pixels.
    known_size = type(quad_size) is int and quad_size > 0
    if known_size and (header["width"] != quad_size or header["height"] != quad_size):
        raise ValueError("Catalog grid.quad_size contradicts delivered GeoTIFF pixel dimensions")
    result["quad_size"] = {"status": "verified" if known_size else "unknown", "catalog": quad_size,
                           "units": "pixels" if known_size else "unknown",
                           "source": [header["width"], header["height"]]}
    result["bands"] = {"status": "not_inferred", "catalog": metadata.get("bands"), "source": header["count"],
                       "reason": "Catalog alpha-band counting convention is not assumed"}
    return result


def _json_safe(value):
    # JSON/Zarr cannot portably represent floating NaN/Inf nodata metadata.
    if isinstance(value, float) and not math.isfinite(value):
        return "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _inside(root: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or "\\" in relative or ":" in relative:
        raise ValueError("Unsafe archive-relative path")
    target = (root / path).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError("Archive path escapes root")
    return target


def _check_root(root: Path, *, create: bool = False) -> bool:
    marker = root / "basemap-archive.json"
    if marker.exists():
        if json.loads(marker.read_text(encoding="utf-8")) != FORMAT:
            raise ValueError("Unsupported Basemap archive format")
        if (root / "operations.sqlite").exists():
            raise ValueError("Cannot mix legacy B0/Scenes and native Basemap archives")
        return True
    # Refuse adoption of any old cube tree, even if its SQLite file is missing.
    if any((root / name).exists() for name in
           ("operations.sqlite", "archive.json", "cubes", "revisions", "basemap.sqlite", "index/current.json")):
        raise ValueError("Use a separate root for the native Basemap archive")
    if create:
        write_json(marker, FORMAT)
    return create


@contextmanager
def _database(root: Path):
    db = sqlite3.connect(root / "basemap.sqlite", timeout=30)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS observations (commit_key TEXT PRIMARY KEY, record_json TEXT NOT NULL)")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _relative(record: dict) -> Path:
    # Bounded hash components also support long supplier IDs on Windows.
    return (Path("cubes") / _digest(record["product_id"])[:16] / record["grid_id"] /
            record["band_schema_id"] / _digest(record["quad_id"])[:12] /
            (record["commit_key"][:32] + ".zarr"))


def _verify(root: Path, record: dict) -> int:
    """Validate both identity/metadata and every pixel/mask window."""
    import numpy as np
    import zarr

    expected_key = _digest([record["product"], record["source_sha256"]])
    if record["commit_key"] != expected_key or record["representation_id"] != expected_key:
        raise ValueError("Observation identity checksum mismatch")
    if record["grid_id"] != _source_grid(record["header"]) or record["band_schema_id"] != _band_schema_id(record["header"]):
        raise ValueError("Native grid/band identity checksum mismatch")
    if any(record[key] != record["product"][key] for key in ("product_id", "mosaic_id", "quad_id")):
        raise ValueError("Product identity disagrees with source metadata")
    if record["catalog_validation"] != _catalog_validation(record["product"], record["header"]):
        raise ValueError("Catalog validation disagrees with committed source metadata")
    if record["store_path"] != _relative(record).as_posix():
        raise ValueError("Store path disagrees with observation identity")
    path = _inside(root, record["store_path"])
    metadata = json.loads((path / "provenance.json").read_text(encoding="utf-8"))
    if _digest(metadata) != record["metadata_sha256"]:
        raise ValueError("Source metadata/pixel manifest checksum mismatch")
    for field in ("commit_key", "representation_id", "product_id", "mosaic_id", "quad_id", "source_sha256",
                  "grid_id", "band_schema_id", "store_path", "product", "header", "catalog_validation",
                  "delivery_scope", "ancillary_assets_status", "source_bytes", "slot"):
        if metadata[field] != record[field]:
            raise ValueError(f"Source metadata mismatch: {field}")
    group = zarr.open_group(str(path), mode="r")
    if dict(group.attrs) != metadata["zarr_attributes"]:
        raise ValueError("Zarr attributes differ from the committed source metadata")
    if dict(group["image"].attrs) != {"grid_id": record["grid_id"], "header_schema": 1}:
        raise ValueError("Zarr image grid metadata differs from the committed source metadata")
    header = metadata["header"]
    expected_names = {f"{kind}_{index}" for index in range(1, header["count"] + 1)
                      for kind in ("band", "mask")}
    if set(metadata["window_hashes"]) != expected_names or set(group["image"].array_keys()) != expected_names:
        raise ValueError("Pixel/mask manifest is incomplete")
    checked = 0
    for variable, windows in metadata["window_hashes"].items():
        array = group["image"][variable]
        index = int(variable.split("_")[1])
        dtype = "uint8" if variable.startswith("mask_") else header["bands"][index - 1]["dtype"]
        if array.shape != (1, header["height"], header["width"]) or array.dtype != np.dtype(dtype):
            raise ValueError(f"Array shape/dtype mismatch: {variable}")
        expected_windows = [(row, col, min(array.chunks[1], header["height"] - row),
                             min(array.chunks[2], header["width"] - col))
                            for row in range(0, header["height"], array.chunks[1])
                            for col in range(0, header["width"], array.chunks[2])]
        if [(win["row"], win["col"], win["height"], win["width"]) for win in windows] != expected_windows:
            raise ValueError(f"Pixel manifest does not cover every source window: {variable}")
        for window in windows:
            row, col = window["row"], window["col"]
            pixels = array[0, row:row + window["height"], col:col + window["width"]]
            if hashlib.sha256(np.ascontiguousarray(pixels).tobytes()).hexdigest() != window["sha256"]:
                raise ValueError(f"Pixel checksum mismatch: {variable}@{row},{col}")
            checked += 1
    return checked


def ingest_basemap(source: Path, *, root: Path, product: dict, expected_sha256: str,
                   chunk_size: int = 512) -> dict:
    """Losslessly archive a GeoTIFF and its masks without resampling or quantizing.

    ``product_id``, ``mosaic_id`` and ``quad_id`` are required opaque strings;
    ``series_id`` may be null. All supplied source metadata is preserved. Query
    membership belongs in the download plan, not the immutable product metadata.
    """
    import rasterio
    import zarr

    source, root = Path(source), Path(root)
    for field in ("product_id", "mosaic_id", "quad_id"):
        if not isinstance(product.get(field), str) or not product[field].strip():
            raise ValueError(f"product.{field} must be a nonempty string")
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64 or any(
            char not in "0123456789abcdefABCDEF" for char in expected_sha256):
        raise ValueError("expected_sha256 must contain 64 hexadecimal characters")
    if not isinstance(chunk_size, int) or not 1 <= chunk_size <= 2048:
        raise ValueError("chunk_size must be 1..2048")
    product = json.loads(json.dumps(product, allow_nan=False))
    source_sha = _sha256(source)
    if source_sha != expected_sha256.lower():
        raise ValueError("Source SHA-256 mismatch")
    with rasterio.open(source) as src:
        if src.driver != "GTiff" or src.crs is None or src.count < 1:
            raise ValueError("Source must be a georeferenced GeoTIFF")
        if any(Path(dependency).resolve() != source.resolve() for dependency in src.files):
            raise ValueError("GeoTIFF has external raster/mask/metadata dependencies; a self-contained source is required")
        header = _source_header(src)
        for band, unit in zip(header["bands"], src.units):
            band["unit"] = unit
        header = _json_safe(header)
        catalog_validation = _catalog_validation(product, header)
        grid_id = _source_grid(header)
        band_schema_id = _band_schema_id(header)
        commit_key = _digest([product, source_sha])
        record = {"commit_key": commit_key, "representation_id": commit_key, "product_id": product["product_id"],
                  "mosaic_id": product["mosaic_id"], "quad_id": product["quad_id"],
                  "source_sha256": source_sha, "source_bytes": source.stat().st_size,
                  "grid_id": grid_id, "band_schema_id": band_schema_id,
                  "product": product, "header": header, "slot": 0,
                  "catalog_validation": catalog_validation, "delivery_scope": "main_quad_image",
                  "ancillary_assets_status": "not_requested"}
        relative = _relative(record)
        record["store_path"] = relative.as_posix()
        # ponytail: one writer per archive; shard locks only if ingestion throughput requires it.
        with _store_lock(root / "locks" / "basemap.lock"):
            if _check_root(root) and not (root / "basemap.sqlite").is_file():
                raise ValueError("Basemap archive ledger is missing")
            _check_root(root, create=True)
            with _database(root) as db:
                row = db.execute("SELECT record_json FROM observations WHERE commit_key=?", (commit_key,)).fetchone()
                if row:
                    present = json.loads(row[0])
                    if any(present.get(key) != value for key, value in record.items()):
                        raise ValueError("An existing source revision has conflicting product metadata")
                    _verify(root, present)
                    return {**present, "status": "reused"}
                final = _inside(root, relative.as_posix())
                if final.exists():
                    # A crash after directory rename but before SQLite commit is recoverable.
                    metadata = json.loads((final / "provenance.json").read_text(encoding="utf-8"))
                    if any(metadata.get(key) != value for key, value in record.items()):
                        raise ValueError("Uncommitted segment conflicts with source identity")
                    record["metadata_sha256"] = _digest(metadata)
                    _verify(root, record)
                    status = "recovered"
                else:
                    staging = _inside(root, f".staging/{uuid.uuid4().hex}.zarr")
                    staging.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        group = zarr.open_group(str(staging), mode="w", zarr_format=3)
                        attributes = {**FORMAT, **record, "source_time_semantics": "product metadata; no inferred cadence"}
                        group.attrs.update(attributes)
                        detail = _fill_raster(src, group, "image", 0, 1, chunk_size=chunk_size)
                        metadata = {**record, "zarr_attributes": attributes,
                                    "window_hashes": detail["window_hashes"]}
                        write_json(staging / "provenance.json", metadata)
                        # The caller's staged source must not change during a long ingest.
                        if _sha256(source) != source_sha:
                            raise ValueError("Source changed while being ingested")
                        record["metadata_sha256"] = _digest(metadata)
                        final.parent.mkdir(parents=True, exist_ok=True)
                        os.rename(staging, final)
                    finally:
                        if staging.exists():
                            shutil.rmtree(staging)
                    status = "committed"
                db.execute("INSERT INTO observations VALUES (?, ?)",
                           (commit_key, json.dumps(record, sort_keys=True, allow_nan=False)))
            return {**record, "status": status}


def records(root: Path) -> list[dict]:
    """Read committed observations (all revisions); never activate/replace a revision."""
    root = Path(root)
    if not _check_root(root):
        return []
    if not (root / "basemap.sqlite").is_file():
        raise ValueError("Basemap archive ledger is missing")
    with closing(sqlite3.connect((root / "basemap.sqlite").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = []
        for key, value in db.execute("SELECT commit_key, record_json FROM observations ORDER BY commit_key"):
            row = json.loads(value)
            if row.get("commit_key") != key:
                raise ValueError("Basemap ledger key disagrees with observation identity")
            rows.append(row)
        return rows


def _index_table(rows):
    import pyarrow as pa

    fields = ("commit_key", "representation_id", "product_id", "mosaic_id", "quad_id", "grid_id", "band_schema_id",
              "source_sha256", "store_path")
    product_fields = ("series_id", "mosaic_name", "cadence_kind", "cadence_raw", "nominal_start_utc",
                      "nominal_end_exclusive_utc", "temporal_status", "profile_status",
                      "source_first_acquired", "source_last_acquired")
    table_rows = [{**{key: row[key] for key in fields},
                   **{key: (None if row["product"].get(key) is None else str(row["product"][key]))
                      for key in product_fields},
                   "product_json": json.dumps(row["product"], sort_keys=True, allow_nan=False),
                   "record_json": json.dumps(row, sort_keys=True, allow_nan=False)} for row in rows]
    schema = pa.schema([(field, pa.string()) for field in (*fields, *product_fields, "product_json", "record_json")])
    return pa.Table.from_pylist(table_rows, schema=schema)


def _read_snapshot(root: Path, snapshot: Path | None = None) -> list[dict]:
    import pyarrow.parquet as pq

    pointer = None
    if snapshot is None:
        current = root / "index" / "current.json"
        if not current.exists():
            raise FileNotFoundError("No published Basemap index; call publish_index (basemap-index) first")
        pointer = json.loads(current.read_text(encoding="utf-8"))
        if pointer["path"] != f"index/{pointer['generation'][:24]}/observations.parquet":
            raise ValueError("Current index pointer path/identity mismatch")
        path = _inside(root, pointer["path"])
        if _sha256(path) != pointer["sha256"]:
            raise ValueError("Published Parquet snapshot checksum mismatch")
    else:
        path = Path(snapshot).resolve()
    if not path.is_relative_to((root / "index").resolve()) or path.name != "observations.parquet":
        raise ValueError("Snapshot must be an observations.parquet generation inside this archive")
    table = pq.read_table(path)
    rows = [json.loads(row["record_json"]) for row in table.to_pylist()]
    if not table.equals(_index_table(rows), check_metadata=True):
        raise ValueError("Parquet snapshot columns/schema disagree with record_json")
    if len({row["commit_key"] for row in rows}) != len(rows):
        raise ValueError("Parquet snapshot contains duplicate observations")
    generation = _digest(sorted(rows, key=lambda row: row["commit_key"]))
    if path.parent.name != generation[:24] or (pointer and pointer["generation"] != generation):
        raise ValueError("Parquet snapshot content/identity mismatch")
    return rows


def publish_index(root: Path) -> Path:
    """Publish one immutable observations.parquet generation and atomically point to it."""
    import pyarrow.parquet as pq

    root = Path(root)
    with _store_lock(root / "locks" / "basemap.lock"):
        if not _check_root(root):
            _check_root(root, create=True)
            with _database(root):
                pass
        rows = records(root)
        generation = _digest(rows)
        relative = Path("index") / generation[:24] / "observations.parquet"
        path = _inside(root, relative.as_posix())
        expected = _index_table(rows)
        if path.exists():
            if not pq.read_table(path).equals(expected, check_metadata=True):
                raise ValueError("Existing immutable Parquet generation has changed")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".part")
            pq.write_table(expected, temporary, compression="zstd")
            os.replace(temporary, path)
        pointer = {"generation": generation, "path": relative.as_posix(), "sha256": _sha256(path)}
        temporary = root / "index" / "current.part"
        write_json(temporary, pointer)
        os.replace(temporary, root / "index" / "current.json")
        return path


def verify_record(root: Path, record: dict) -> None:
    """Raise on an altered identity, missing segment, metadata error, or pixel corruption."""
    _verify(Path(root), record)


def verify_archive(root: Path) -> list[dict]:
    """Verify the ledger, published snapshots and every committed pixel/mask."""
    root, result = Path(root), []
    try:
        rows = records(root)
        if not _check_root(root):
            return result
    except Exception as exc:
        return [{"commit_key": None, "status": "corrupt", "windows_checked": 0,
                 "errors": [f"{type(exc).__name__}: {exc}"]}]
    try:
        current = _read_snapshot(root)
        if sorted(current, key=lambda row: row["commit_key"]) != rows:
            raise ValueError("Current Basemap index and ledger observations disagree")
        ledger = {row["commit_key"]: row for row in rows}
        for path in sorted((root / "index").glob("*/observations.parquet")):
            if any(ledger.get(row["commit_key"]) != row for row in _read_snapshot(root, path)):
                raise ValueError("Historical Basemap index observation is absent or differs from ledger")
        segments = {path.relative_to(root).as_posix() for path in (root / "cubes").rglob("*.zarr")}
        if segments != {row["store_path"] for row in rows}:
            raise ValueError("Basemap segment membership and ledger observations disagree")
    except Exception as exc:
        result.append({"commit_key": None, "status": "corrupt", "windows_checked": 0,
                       "errors": [f"{type(exc).__name__}: {exc}"]})
    for row in rows:
        try:
            checked = _verify(Path(root), row)
            result.append({"commit_key": row["commit_key"], "status": "verified", "windows_checked": checked, "errors": []})
        except Exception as exc:
            result.append({"commit_key": row["commit_key"], "status": "corrupt", "windows_checked": 0,
                           "errors": [f"{type(exc).__name__}: {exc}"]})
    return result


def read_timeseries(root: Path, *, product_id: str | list[str], quad_id: str, snapshot: Path | None = None,
                    bands: list[int] | None = None, grid_id: str | None = None,
                    band_schema_id: str | None = None, representation_ids: list[str] | None = None) -> dict:
    """Return native per-band arrays, masks, and complete source provenance.

    A missing snapshot pins index/current.json once; an explicit Parquet path pins
    a historical view. Multiple revisions require an explicit representation_ids
    selection. No date or value is fabricated for unknown intervals or nodata.
    """
    import numpy as np
    import zarr

    product_ids = [product_id] if isinstance(product_id, str) else product_id
    if not isinstance(product_ids, list) or not product_ids or any(
            not isinstance(value, str) or not value.strip() for value in product_ids):
        raise ValueError("product_id must be a nonempty string or explicit list of product IDs")
    root = Path(root)
    _check_root(root)
    rows = _read_snapshot(root, snapshot)
    selected = [row for row in rows if row["product_id"] in product_ids and row["quad_id"] == quad_id
                and (grid_id is None or row["grid_id"] == grid_id)
                and (band_schema_id is None or row["band_schema_id"] == band_schema_id)]
    if representation_ids is not None:
        if not isinstance(representation_ids, list) or not representation_ids or any(
                not isinstance(value, str) for value in representation_ids):
            raise ValueError("representation_ids must be an explicit nonempty list")
        if not set(representation_ids) <= {row["representation_id"] for row in selected}:
            raise ValueError("Requested representation is absent from the selected products/layout/snapshot")
        selected = [row for row in selected if row["representation_id"] in representation_ids]
    selected.sort(key=lambda row: (_source_time_key(row["product"].get("source_first_acquired")),
                                   row["mosaic_id"], row["commit_key"]))
    if not selected:
        return {"pixels": {}, "masks": {}, "observations": []}
    if len({(row["grid_id"], row["band_schema_id"]) for row in selected}) != 1:
        raise ValueError("Incompatible grids/band schemas; read each native layout separately")
    if representation_ids is None and len({(row["product_id"], row["mosaic_id"], row["quad_id"])
                                           for row in selected}) != len(selected):
        raise ValueError("Multiple source revisions; explicitly select representation_ids")
    indexes = list(range(1, selected[0]["header"]["count"] + 1)) if bands is None else list(bands)
    if not indexes or len(set(indexes)) != len(indexes) or any(
            not isinstance(index, int) or not 1 <= index <= selected[0]["header"]["count"] for index in indexes):
        raise ValueError("bands must contain unique 1-based source band indexes")
    pixels = {f"band_{index}": [] for index in indexes}
    masks = {f"band_{index}": [] for index in indexes}
    for row in selected:
        _verify(root, row)
        group = zarr.open_group(str(_inside(root, row["store_path"])), mode="r")["image"]
        for index in indexes:
            pixels[f"band_{index}"].append(group[f"band_{index}"][0])
            masks[f"band_{index}"].append(group[f"mask_{index}"][0])
    return {"pixels": {key: np.stack(values) for key, values in pixels.items()},
            "masks": {key: np.stack(values) for key, values in masks.items()}, "observations": selected}
