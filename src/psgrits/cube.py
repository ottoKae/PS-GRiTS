"""Ingest one delivered raster at a time into native-grid Zarr without a TIFF file."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

from .core import write_json


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


@contextmanager
def _store_lock(path: Path):
    """OS-level advisory lock; supports Windows and POSIX processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            lock.seek(0)
            if os.name == "nt":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


@contextmanager
def _database(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(root / "operations.sqlite", timeout=30)
    try:
        # WAL initialization can fail immediately when two new connections race.
        # ponytail: serialize setup only; use one-time migrations if setup becomes a bottleneck.
        with _store_lock(root / "locks" / "operations_init.lock"):
            if connection.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS components (
                    commit_key TEXT PRIMARY KEY, logical_key TEXT NOT NULL,
                    series_id TEXT NOT NULL, mosaic_id TEXT NOT NULL, quad_id TEXT NOT NULL,
                    component TEXT NOT NULL, month TEXT NOT NULL, source_sha256 TEXT NOT NULL,
                    store_path TEXT NOT NULL, group_name TEXT NOT NULL, slot INTEGER NOT NULL,
                    grid_id TEXT NOT NULL, metadata_path TEXT NOT NULL, order_id TEXT,
                    committed_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS active_components (
                    logical_key TEXT PRIMARY KEY, commit_key TEXT NOT NULL,
                    FOREIGN KEY(commit_key) REFERENCES components(commit_key)
                );
            """)
        yield connection
    finally:
        connection.close()


def _source_header(src) -> dict:
    namespaces = {}
    try:
        for name in src.tag_namespaces():
            namespaces[name] = src.tags(ns=name)
    except AttributeError:
        pass
    bands = []
    for index in src.indexes:
        band_namespaces = {}
        try:
            for name in src.tag_namespaces(index):
                band_namespaces[name] = src.tags(index, ns=name)
        except AttributeError:
            pass
        bands.append({"index": index, "dtype": src.dtypes[index - 1],
                      "description": src.descriptions[index - 1],
                      "colorinterp": src.colorinterp[index - 1].name,
                      "mask_flags": [flag.name for flag in src.mask_flag_enums[index - 1]],
                      "nodata": src.nodatavals[index - 1], "scale": src.scales[index - 1],
                      "offset": src.offsets[index - 1], "tags": src.tags(index),
                      "tag_namespaces": band_namespaces})
    return {"crs_wkt": src.crs.to_wkt() if src.crs else None,
            "crs_epsg": src.crs.to_epsg() if src.crs else None,
            "transform": list(src.transform)[:6], "width": src.width, "height": src.height,
            "count": src.count, "driver": src.driver, "tags": src.tags(),
            "tag_namespaces": namespaces, "bands": bands}


def _source_grid(header: dict) -> str:
    return _digest({key: header[key] for key in ("crs_wkt", "transform", "width", "height")})[:20]


def _source_layout(header: dict) -> str:
    """Keep months with different sensor band layouts in separate annual arrays."""
    return _digest({"count": header["count"],
                    "dtypes": [band["dtype"] for band in header["bands"]]})[:16]


def _metadata_safe(value: str) -> str:
    if not value or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in value):
        raise ValueError(f"Unsafe ID: {value!r}")
    return value


def _fill_raster(src, root_group, component: str, slot: int, length: int, *, chunk_size: int) -> dict:
    import numpy as np
    from zarr.codecs import BloscCodec, Delta
    from rasterio.windows import Window

    if not 1 <= chunk_size <= 2048:
        raise ValueError("chunk_size must be 1..2048")
    group = root_group.require_group(component)
    header = _source_header(src)
    grid_id = _source_grid(header)
    if "grid_id" in group.attrs and group.attrs["grid_id"] != grid_id:
        raise ValueError("Component grid changed; use a separate grid store")
    group.attrs["grid_id"] = grid_id
    group.attrs["header_schema"] = 1
    codec = BloscCodec(cname="zstd", clevel=3, shuffle="bitshuffle")
    rgb_codec = BloscCodec(cname="zstd", clevel=3, shuffle="noshuffle")
    arrays = []
    for index in src.indexes:
        per_band = []
        for name, dtype in ((f"band_{index}", src.dtypes[index - 1]), (f"mask_{index}", "uint8")):
            if name in group:
                array = group[name]
                if array.shape != (length, src.height, src.width) or str(array.dtype) != str(np.dtype(dtype)):
                    raise ValueError("Zarr shape/dtype mismatch")
            else:
                # Adjacent uint8 display pixels benefit from reversible differences.
                predict_rgb = (component == "image" and name.startswith("band_")
                               and np.dtype(dtype) == np.dtype("uint8")
                               and header["bands"][index - 1]["colorinterp"] in {"red", "green", "blue"})
                array = group.create_array(name, shape=(length, src.height, src.width),
                                           chunks=(1, min(chunk_size, src.height), min(chunk_size, src.width)),
                                           dtype=dtype, filters=[Delta(dtype="uint8")] if predict_rgb else [],
                                           compressors=[rgb_codec if predict_rgb else codec],
                                           dimension_names=["time", "y", "x"])
            per_band.append(array)
        arrays.append(per_band)
    hashes: dict[str, list[dict]] = {f"{kind}_{i}": [] for i in src.indexes for kind in ("band", "mask")}
    for row in range(0, src.height, chunk_size):
        for col in range(0, src.width, chunk_size):
            win = Window(col, row, min(chunk_size, src.width - col), min(chunk_size, src.height - row))
            pixels = src.read(indexes=list(src.indexes), window=win)
            masks = src.read_masks(indexes=list(src.indexes), window=win)
            region = (slot, slice(row, row + int(win.height)), slice(col, col + int(win.width)))
            for band_index, (pixel_array, mask_array) in enumerate(arrays):
                for kind, target, source in (("band", pixel_array, pixels[band_index]),
                                             ("mask", mask_array, masks[band_index])):
                    target[region] = source
                    written = target[region]
                    if not np.array_equal(written, source, equal_nan=True):
                        raise RuntimeError(f"Zarr roundtrip mismatch: {component}/{kind}_{band_index + 1}")
                    value = np.ascontiguousarray(source).tobytes()
                    hashes[f"{kind}_{band_index + 1}"].append({
                        "row": row, "col": col, "height": int(win.height), "width": int(win.width),
                        "sha256": hashlib.sha256(value).hexdigest()})
    return {"header": header, "grid_id": grid_id, "window_hashes": hashes}


def _consume_stream(stream, memfile, expected: dict, max_asset_bytes: int) -> tuple[str, int]:
    size = expected.get("size")
    if size is not None and int(size) > max_asset_bytes:
        raise ValueError(f"Asset exceeds memory input limit: {size} > {max_asset_bytes}")
    sha = hashlib.sha256()
    md5 = hashlib.md5()  # Only for comparing a supplier-provided legacy digest.
    received = 0
    while chunk := stream.read(1024 * 1024):
        received += len(chunk)
        if received > max_asset_bytes:
            raise ValueError("Asset exceeded memory input limit while streaming")
        sha.update(chunk)
        md5.update(chunk)
        memfile.write(chunk)
    if size is not None and received != int(size):
        raise RuntimeError(f"Source length mismatch: {received} != {size}")
    digests = expected.get("digests") or {}
    if digests.get("sha256") and sha.hexdigest().lower() != digests["sha256"].lower():
        raise RuntimeError("Source SHA-256 mismatch")
    if digests.get("md5") and md5.hexdigest().lower() != digests["md5"].lower():
        raise RuntimeError("Source MD5 mismatch")
    return sha.hexdigest(), received


def ingest_raster(stream, *, root: Path, product: dict, component: str,
                  manifest_entry: dict, order_id: str = "", max_asset_bytes: int = 512 * 1024 * 1024,
                  chunk_size: int = 512) -> dict:
    """Accept a byte stream; persist only Zarr, metadata and commit records."""
    import rasterio
    import zarr
    from rasterio.io import MemoryFile

    if component not in {"image", "udm2", "legacy_udm", "sourcetrace"}:
        raise ValueError("Unknown raster component")
    for field in ("series_id", "mosaic_id", "quad_id"):
        _metadata_safe(product[field])
    month = product["month"]
    if len(month) != 7 or month[4] != "-" or not month[:4].isdigit() or not month[5:].isdigit() or not 1 <= int(month[5:]) <= 12:
        raise ValueError("Invalid monthly slot")
    if manifest_entry.get("path", "").lower().endswith("_clip.tif"):
        raise ValueError("Clipped TIFF cannot be ingested as a full quad")
    if not manifest_entry.get("path", "").lower().endswith(".tif"):
        raise ValueError("Expected an un-clipped TIFF manifest entry")
    logical_key = _digest([product["series_id"], product["mosaic_id"], product["quad_id"], component])
    with MemoryFile() as memfile:
        source_sha, received = _consume_stream(stream, memfile, manifest_entry, max_asset_bytes)
        commit_key = _digest([logical_key, source_sha])
        with memfile.open() as src:
            if src.driver != "GTiff" or src.crs is None or src.count < 1:
                raise ValueError("Source is not a georeferenced GeoTIFF")
            header = _source_header(src)
            grid_id = _source_grid(header)
            layout_id = _source_layout(header)
            stem = Path("cubes") / product["series_id"] / grid_id / layout_id / product["quad_id"]
            lock_path = root / "locks" / (product["series_id"] + "_" + grid_id + "_" + product["quad_id"] + ".lock")
            with _store_lock(lock_path):
                with _database(root) as db:
                    active = db.execute("SELECT commit_key FROM active_components WHERE logical_key=?", (logical_key,)).fetchone()
                    present = db.execute("SELECT commit_key,store_path,metadata_path FROM components WHERE commit_key=?",
                                         (commit_key,)).fetchone()
                    if present:
                        if not (root / present[1]).exists() or not (root / present[2]).exists():
                            raise RuntimeError("Committed component files are missing; run quad-verify before resuming")
                        if not active or active[0] != commit_key:
                            db.execute("""INSERT INTO active_components(logical_key,commit_key) VALUES (?,?)
                                          ON CONFLICT(logical_key) DO UPDATE SET commit_key=excluded.commit_key""",
                                       (logical_key, commit_key))
                            db.commit()
                            return {"status": "reactivated", "commit_key": commit_key, "source_bytes": received}
                        return {"status": "reused", "commit_key": commit_key, "source_bytes": received}
                    annual_path = stem / (month[:4] + ".zarr")
                    occupied = db.execute("""SELECT 1 FROM components
                        WHERE store_path=? AND group_name=? AND slot=? LIMIT 1""",
                        (annual_path.as_posix(), component, int(month[5:]) - 1)).fetchone()
                    revision = bool(active or occupied)
                relative = (Path("revisions") / product["series_id"] / grid_id / layout_id / product["quad_id"] /
                            month / (commit_key[:20] + ".zarr")) if revision else annual_path
                slot = 0 if revision else int(month[5:]) - 1
                length = 1 if revision else 12
                store_path = root / relative
                store_path.parent.mkdir(parents=True, exist_ok=True)
                group = zarr.open_group(str(store_path), mode="a", zarr_format=3)
                group.attrs.update({"schema_version": 1, "series_id": product["series_id"],
                                    "quad_id": product["quad_id"], "grid_id": grid_id, "layout_id": layout_id,
                                    "crs_wkt": header["crs_wkt"], "transform": header["transform"],
                                    "width": header["width"], "height": header["height"],
                                    "band_count": header["count"],
                                    "dtypes": [band["dtype"] for band in header["bands"]],
                                    "year": int(month[:4]), "revision_store": revision})
                if "time" not in group:
                    import numpy as np
                    group.create_array("time", data=np.asarray(
                                       [int(month.replace("-", ""))] if revision else
                                       [int(f"{month[:4]}{index:02d}") for index in range(1, 13)], dtype="int32"),
                                       dimension_names=["time"])
                detail = _fill_raster(src, group, component, slot, length, chunk_size=chunk_size)
                metadata_path = root / "provenance" / (commit_key + ".json")
                metadata = {"commit_key": commit_key, "logical_key": logical_key,
                            "product": product, "component": component, "source_sha256": source_sha,
                            "source_bytes": received, "supplier_digest_verified": bool((manifest_entry.get("digests") or {}).get("sha256")
                                                                              or (manifest_entry.get("digests") or {}).get("md5")),
                            "manifest_entry": {key: manifest_entry.get(key) for key in ("path", "size", "digests")},
                            "store_path": relative.as_posix(), "layout_id": layout_id, "slot": slot, **detail}
                write_json(metadata_path, metadata)
                with _database(root) as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("""INSERT OR IGNORE INTO components
                        (commit_key,logical_key,series_id,mosaic_id,quad_id,component,month,source_sha256,
                         store_path,group_name,slot,grid_id,metadata_path,order_id)
                         VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                               (commit_key, logical_key, product["series_id"], product["mosaic_id"],
                                product["quad_id"], component, month, source_sha, relative.as_posix(),
                                component, slot, grid_id, metadata_path.relative_to(root).as_posix(), order_id))
                    db.execute("""INSERT INTO active_components(logical_key,commit_key) VALUES (?,?)
                                ON CONFLICT(logical_key) DO UPDATE SET commit_key=excluded.commit_key""",
                               (logical_key, commit_key))
                    db.commit()
                return {"status": "committed", "commit_key": commit_key,
                        "store_path": relative.as_posix(), "slot": slot, "grid_id": grid_id,
                        "source_bytes": received}


def ingest_url(url: str, **kwargs) -> dict:
    if urlparse(url).scheme != "https":
        raise ValueError("Only HTTPS delivery links are accepted")
    with urlopen(url, timeout=120) as source:
        return ingest_raster(source, **kwargs)


def active_components(root: Path) -> list[dict]:
    if not (root / "operations.sqlite").exists():
        return []
    with _database(root) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("""SELECT c.* FROM components c
                      JOIN active_components a ON a.commit_key=c.commit_key
                      ORDER BY c.series_id,c.quad_id,c.month,c.component""")]


def verify_active_components(root: Path) -> list[dict]:
    """Re-read every committed Zarr window against the ingestion-time pixel hashes."""
    import numpy as np
    import zarr

    results = []
    for row in active_components(root):
        checked = 0
        errors = []
        try:
            metadata = json.loads((root / row["metadata_path"]).read_text(encoding="utf-8"))
            group = zarr.open_group(str(root / row["store_path"]), mode="r")[row["component"]]
            header = metadata["header"]
            count, height, width = (header[key] for key in ("count", "height", "width"))
            if any(type(value) is not int or value < 1 for value in (count, height, width)):
                raise ValueError("Invalid committed raster dimensions")
            variables = {f"{kind}_{index}" for index in range(1, count + 1) for kind in ("band", "mask")}
            if set(metadata["window_hashes"]) != variables or set(group.array_keys()) != variables:
                raise ValueError("Incomplete committed array hash coverage")
            for variable, windows in metadata["window_hashes"].items():
                array = group[variable]
                if array.ndim != 3 or array.shape[1:] != (height, width) or not 0 <= row["slot"] < array.shape[0]:
                    raise ValueError("Committed raster dimensions differ from provenance")
                # Existing yearly arrays can receive later months with different
                # ingestion windows; hash coverage follows provenance, not chunks.
                origins = [window for window in windows if window["row"] == 0 and window["col"] == 0]
                if len(origins) != 1:
                    raise ValueError("Missing or duplicate committed origin window")
                block_height, block_width = origins[0]["height"], origins[0]["width"]
                if (type(block_height) is not int or type(block_width) is not int
                        or not 1 <= block_height <= height or not 1 <= block_width <= width):
                    raise ValueError("Invalid committed hash window dimensions")
                expected = {(r, c, min(block_height, height - r), min(block_width, width - c))
                            for r in range(0, height, block_height) for c in range(0, width, block_width)}
                actual = [tuple(window[key] for key in ("row", "col", "height", "width")) for window in windows]
                if (len(actual) != len(expected) or set(actual) != expected
                        or any(type(value) is not int for bounds in actual for value in bounds)):
                    raise ValueError("Incomplete or duplicate committed window hash coverage")
                for window in windows:
                    r, c = window["row"], window["col"]
                    data = array[row["slot"], r:r + window["height"], c:c + window["width"]]
                    digest = hashlib.sha256(np.ascontiguousarray(data).tobytes()).hexdigest()
                    checked += 1
                    if digest != window["sha256"]:
                        errors.append(f"{variable}@{r},{c}")
        except (OSError, KeyError, ValueError, TypeError) as exc:
            errors.append(f"unreadable:{type(exc).__name__}")
        results.append({"commit_key": row["commit_key"], "month": row["month"],
                        "mosaic_id": row["mosaic_id"], "quad_id": row["quad_id"],
                        "component": row["component"], "windows_checked": checked,
                        "status": "verified" if not errors else "corrupt", "errors": errors})
    return results
