"""B0 Visual Quad archive: original JPEG chunks in annual Zarr v3 stores."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import struct
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Callable

import google_crc32c
import imagecodecs.zarr as imagecodecs_zarr
import numpy as np
import rasterio
import tifffile
import zarr
from zarr.codecs import BloscCodec
from zarr.core.buffer.cpu import Buffer
from zarr.storage import LocalStore

from .core import write_json
from .cube import _digest, _source_grid, _source_header, _store_lock


ARRAY_NAMES = tuple([f"band_{i}" for i in range(1, 5)] + [f"mask_{i}" for i in range(1, 5)])
RGB_NAMES = {"band_1", "band_2", "band_3"}
MAX_U64 = 2**64 - 1
DOT_KEYS = {"name": "default", "configuration": {"separator": "."}}


def _check_store_path(path: Path) -> None:
    """Fail before writing when a Windows atomic metadata path reaches MAX_PATH."""
    probe = path.absolute() / ("zarr." + "0" * 32 + ".partial")
    if os.name == "nt" and len(str(probe)) >= 260:
        raise OSError(f"B0 archive root is too deep for reliable Windows writes ({len(str(probe))} chars); "
                      "choose a shorter output root")


class ShardIndexCache:
    """Process-level LRU budget shared by all open annual stores."""

    def __init__(self, capacity_bytes: int = 64 << 20):
        self.capacity_bytes = capacity_bytes
        self._values: OrderedDict[tuple[str, str, int], bytes] = OrderedDict()
        self._lock = threading.Lock()
        self._resident = 0
        self.stats = {"requests": 0, "hits": 0, "misses": 0,
                      "fetches": 0, "fetch_bytes": 0, "evictions": 0}

    def get(self, key):
        with self._lock:
            self.stats["requests"] += 1
            value = self._values.get(key)
            if value is None:
                self.stats["misses"] += 1
                return None
            self._values.move_to_end(key)
            self.stats["hits"] += 1
            return Buffer.from_bytes(value)

    def retain(self, key, value) -> None:
        if value is None:
            return
        encoded = value.to_bytes()
        with self._lock:
            self.stats["fetches"] += 1
            self.stats["fetch_bytes"] += len(encoded)
            if len(encoded) > self.capacity_bytes:
                return
            previous = self._values.pop(key, None)
            if previous is not None:
                self._resident -= len(previous)
            self._values[key] = encoded
            self._resident += len(encoded)
            while self._resident > self.capacity_bytes:
                _, evicted = self._values.popitem(last=False)
                self._resident -= len(evicted)
                self.stats["evictions"] += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {**self.stats, "entries": len(self._values),
                    "resident_bytes": self._resident,
                    "capacity_bytes": self.capacity_bytes}


class IndexCacheLocalStore(LocalStore):
    """LocalStore using a shared bounded cache for immutable shard indexes."""

    def __init__(self, root: Path, *, read_only: bool = True,
                 index_cache: ShardIndexCache | None = None,
                 index_cache_bytes: int = 64 << 20):
        super().__init__(root, read_only=read_only)
        self.index_cache = index_cache or ShardIndexCache(index_cache_bytes)

    def _index_key(self, key, byte_range):
        from zarr.abc.store import SuffixByteRequest
        if (isinstance(byte_range, SuffixByteRequest)
                and str(key).split("/")[-1].startswith("c.")):
            return str(self.root), str(key), int(byte_range.suffix)
        return None

    async def get(self, key, prototype=None, byte_range=None):
        cache_key = self._index_key(key, byte_range)
        cached = None if cache_key is None else self.index_cache.get(cache_key)
        if cached is not None:
            return cached
        value = await super().get(key, prototype, byte_range)
        if cache_key is not None:
            self.index_cache.retain(cache_key, value)
        return value

    def get_sync(self, key, *, prototype=None, byte_range=None):
        cache_key = self._index_key(key, byte_range)
        cached = None if cache_key is None else self.index_cache.get(cache_key)
        if cached is not None:
            return cached
        value = super().get_sync(key, prototype=prototype, byte_range=byte_range)
        if cache_key is not None:
            self.index_cache.retain(cache_key, value)
        return value

    async def get_partial_values(self, prototype, key_ranges):
        return [await self.get(key, prototype, byte_range)
                for key, byte_range in key_ranges]

    def index_cache_snapshot(self) -> dict:
        return self.index_cache.snapshot()


_PROCESS_INDEX_CACHE = ShardIndexCache(64 << 20)


def shared_index_cache() -> ShardIndexCache:
    """Return the frozen 64 MiB process-level index cache."""
    return _PROCESS_INDEX_CACHE


def materialize_jpeg(tables: bytes, tile: bytes) -> bytes:
    """Make one abbreviated TIFF JPEG tile independently decodable."""
    if not tables.startswith(b"\xff\xd8") or not tables.endswith(b"\xff\xd9"):
        raise ValueError("Unsupported TIFF JPEGTables markers")
    if not tile.startswith(b"\xff\xd8") or not tile.endswith(b"\xff\xd9"):
        raise ValueError("Unsupported abbreviated JPEG tile markers")
    return tables[:-2] + tile[2:]


def _morton(coords: tuple[int, ...]) -> int:
    bits = max((value.bit_length() for value in coords), default=0)
    return sum(((value >> bit) & 1) << (bit * len(coords) + axis)
               for bit in range(bits) for axis, value in enumerate(coords))


def pack_indexed_shard(chunks: dict[tuple[int, ...], bytes], shape: tuple[int, ...]) -> bytes:
    """Pack already-encoded chunks into the standard sharding_indexed wire format."""
    if any(len(coord) != len(shape) or any(i < 0 or i >= n for i, n in zip(coord, shape))
           for coord in chunks):
        raise ValueError("Inner chunk coordinate lies outside the shard")
    index = np.full(shape + (2,), MAX_U64, dtype="<u8")
    payload = bytearray()
    for coord in sorted(chunks, key=_morton):
        value = chunks[coord]
        index[coord + (0,)] = len(payload)
        index[coord + (1,)] = len(value)
        payload.extend(value)
    encoded_index = index.tobytes(order="C")
    return bytes(payload) + encoded_index + struct.pack("<I", google_crc32c.value(encoded_index))


def _layout_id(shard_edge: int | None) -> str:
    return "b0_c512" if shard_edge is None else f"b0_c512_s{shard_edge}"


def _database(root: Path) -> sqlite3.Connection:
    root.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(root / "operations.sqlite", timeout=30)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS b0_sources (
            source_id TEXT PRIMARY KEY, series_id TEXT NOT NULL, mosaic_id TEXT NOT NULL,
            quad_id TEXT NOT NULL, month TEXT NOT NULL, source_sha256 TEXT NOT NULL,
            source_bytes INTEGER NOT NULL, header_json TEXT NOT NULL,
            UNIQUE(series_id,mosaic_id,quad_id,source_sha256)
        );
        CREATE INDEX IF NOT EXISTS b0_sources_quad_month ON b0_sources(series_id,quad_id,month);
        CREATE TABLE IF NOT EXISTS b0_stores (
            store_id TEXT PRIMARY KEY, store_path TEXT NOT NULL UNIQUE, series_id TEXT NOT NULL,
            quad_id TEXT NOT NULL, grid_id TEXT NOT NULL, year INTEGER NOT NULL,
            layout_id TEXT NOT NULL, revision_store INTEGER NOT NULL,
            UNIQUE(series_id,quad_id,grid_id,year,layout_id,store_path)
        );
        CREATE INDEX IF NOT EXISTS b0_stores_lookup
            ON b0_stores(series_id,quad_id,grid_id,year,layout_id);
        CREATE TABLE IF NOT EXISTS b0_representations (
            representation_id TEXT PRIMARY KEY, logical_id TEXT NOT NULL, source_id TEXT NOT NULL,
            store_id TEXT NOT NULL, series_id TEXT NOT NULL, mosaic_id TEXT NOT NULL,
            quad_id TEXT NOT NULL, grid_id TEXT NOT NULL, component TEXT NOT NULL,
            month TEXT NOT NULL, slot INTEGER NOT NULL, layout_id TEXT NOT NULL,
            manifest_path TEXT NOT NULL, committed_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(source_id) REFERENCES b0_sources(source_id),
            FOREIGN KEY(store_id) REFERENCES b0_stores(store_id)
        );
        CREATE INDEX IF NOT EXISTS b0_representation_month
            ON b0_representations(series_id,quad_id,grid_id,month,component);
        CREATE INDEX IF NOT EXISTS b0_representation_resolve
            ON b0_representations(series_id,quad_id,month,layout_id,component);
        CREATE TABLE IF NOT EXISTS b0_active_representations (
            logical_id TEXT PRIMARY KEY, representation_id TEXT NOT NULL,
            FOREIGN KEY(representation_id) REFERENCES b0_representations(representation_id)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS b0_active_representation
            ON b0_active_representations(representation_id);
    """)
    return connection


def _create_store(path: Path, *, header: dict, series_id: str, quad_id: str,
                  grid_id: str, year: int, layout_id: str, shard_edge: int | None,
                  revision: bool) -> dict[str, zarr.Array]:
    imagecodecs_zarr.register_codecs()
    root = zarr.open_group(str(path), mode="a", zarr_format=3)
    attrs = {"schema_version": 2, "archive_format": "psgrits-b0-v1",
             "series_id": series_id, "quad_id": quad_id, "grid_id": grid_id,
             "layout_id": layout_id, "crs_wkt": header["crs_wkt"],
             "transform": header["transform"], "width": header["width"],
             "height": header["height"], "band_count": header["count"],
             "dtypes": [band["dtype"] for band in header["bands"]],
             "year": year, "revision_store": revision}
    if root.attrs and any(root.attrs.get(key) != value for key, value in attrs.items()):
        raise ValueError("Existing annual store metadata differs from this source")
    root.attrs.update(attrs)
    if "time" not in root:
        root.create_array("time", data=np.asarray([year * 100 + month for month in range(1, 13)], dtype="int32"),
                          chunks=(12,), dimension_names=("time",), chunk_key_encoding=DOT_KEYS)
    image = root.require_group("image")
    arrays = {}
    for name in ARRAY_NAMES:
        if name in image:
            arrays[name] = image[name]
            continue
        options = {"shape": (12, header["height"], header["width"]),
                   "chunks": (1, 512, 512), "dtype": "uint8", "fill_value": 0,
                   "dimension_names": ("time", "y", "x"),
                   "chunk_key_encoding": DOT_KEYS}
        if shard_edge:
            options["shards"] = (1, shard_edge, shard_edge)
        if name in RGB_NAMES:
            options.update(serializer=imagecodecs_zarr.Jpeg(), compressors=[])
        else:
            options.update(compressors=[BloscCodec(cname="zstd", clevel=3, shuffle="bitshuffle")])
        arrays[name] = image.create_array(name, **options)
    return arrays


def _inspect_source(payload: bytes) -> tuple[dict, dict]:
    with rasterio.open(io.BytesIO(payload)) as src:
        header = _source_header(src)
    with tifffile.TiffFile(io.BytesIO(payload)) as tif:
        page = tif.pages[0]
        profile = {"compression": int(page.compression), "planarconfig": int(page.planarconfig),
                   "photometric": int(page.photometric), "tile_height": page.tilelength,
                   "tile_width": page.tilewidth, "tile_count": len(page.dataoffsets),
                   "samples_per_pixel": page.samplesperpixel,
                   "jpegtables_sha256": hashlib.sha256(bytes(page.tags["JPEGTables"].value)).hexdigest()}
    expected = 4 * ((header["height"] + 511) // 512) * ((header["width"] + 511) // 512)
    if (header["count"], profile["compression"], profile["planarconfig"],
            profile["tile_height"], profile["tile_width"], profile["tile_count"]) != (4, 7, 2, 512, 512, expected):
        raise ValueError(f"Unsupported B0 TIFF profile: {profile}")
    return header, profile


def _write_source(payload: bytes, store_root: Path, arrays: dict[str, zarr.Array], slot: int,
                  shard_edge: int | None) -> tuple[dict, int]:
    store = LocalStore(store_root)
    manifest = {name: [] for name in ARRAY_NAMES}
    windows = 0
    with (tifffile.TiffFile(io.BytesIO(payload)) as tif,
          io.BytesIO(payload) as handle,
          rasterio.open(io.BytesIO(payload)) as src):
        page = tif.pages[0]
        tables = bytes(page.tags["JPEGTables"].value)
        tile_rows, tile_cols = (src.height + 511) // 512, (src.width + 511) // 512
        tiles_per_band = tile_rows * tile_cols
        inner_edge = 1 if shard_edge is None else shard_edge // 512
        for shard_row in range(0, tile_rows, inner_edge):
            for shard_col in range(0, tile_cols, inner_edge):
                for band in range(3):
                    chunks = {}
                    for tile_row in range(shard_row, min(shard_row + inner_edge, tile_rows)):
                        for tile_col in range(shard_col, min(shard_col + inner_edge, tile_cols)):
                            position = tile_row * tile_cols + tile_col
                            offset = band * tiles_per_band + position
                            handle.seek(page.dataoffsets[offset])
                            encoded = materialize_jpeg(tables, handle.read(page.databytecounts[offset]))
                            coord = (0, tile_row - shard_row, tile_col - shard_col)
                            chunks[coord] = encoded
                            manifest[f"band_{band + 1}"].append({"tile_row": tile_row, "tile_col": tile_col,
                                "encoded_bytes": len(encoded), "encoded_sha256": hashlib.sha256(encoded).hexdigest()})
                    key = (f"image/band_{band + 1}/c.{slot}.{shard_row // inner_edge}."
                           f"{shard_col // inner_edge}")
                    payload = next(iter(chunks.values())) if shard_edge is None else pack_indexed_shard(
                        chunks, (1, inner_edge, inner_edge))
                    store.set_sync(key, Buffer.from_bytes(payload))
                windows += 1
        for band in range(4):
            for row in range(0, src.height, 512):
                for col in range(0, src.width, 512):
                    window = rasterio.windows.Window(col, row, 512, 512)
                    values = src.read(band + 1, window=window)
                    masks = src.read_masks(band + 1, window=window)
                    manifest[f"band_{band + 1}"].append({"pixel_row": row, "pixel_col": col,
                        "pixel_sha256": hashlib.sha256(values.tobytes()).hexdigest()})
                    manifest[f"mask_{band + 1}"].append({"pixel_row": row, "pixel_col": col,
                        "pixel_sha256": hashlib.sha256(masks.tobytes()).hexdigest()})
            if band == 3:
                arrays["band_4"][slot] = src.read(4)
            arrays[f"mask_{band + 1}"][slot] = src.read_masks(band + 1)
    return manifest, windows


def _verify(path: Path, payload: bytes, slot: int) -> dict:
    imagecodecs_zarr.register_codecs()
    group = zarr.open_group(str(path), mode="r")["image"]
    checked = mismatches = 0
    with rasterio.open(io.BytesIO(payload)) as src:
        for row in range(0, src.height, 512):
            for col in range(0, src.width, 512):
                window = rasterio.windows.Window(col, row, 512, 512)
                bands, masks = src.read(window=window), src.read_masks(window=window)
                region = (slot, slice(row, row + 512), slice(col, col + 512))
                for band in range(4):
                    actual = np.asarray(group[f"band_{band + 1}"][region])
                    actual_mask = np.asarray(group[f"mask_{band + 1}"][region])
                    mismatches += int(np.count_nonzero(actual != bands[band]))
                    mismatches += int(np.count_nonzero(actual_mask != masks[band]))
                    checked += actual.size + actual_mask.size
    return {"values_checked": checked, "mismatched_values": mismatches, "passed": mismatches == 0}


def ingest_file(source: Path, *, root: Path, product: dict, expected_sha256: str,
                shard_edge: int | str | None,
                _fault_inject: Callable[[str], None] | None = None) -> dict:
    """Read a local Visual Quad without modifying it, then commit its pixel cube."""
    return ingest_bytes(source.read_bytes(), source_label=str(source), root=root, product=product,
                        expected_sha256=expected_sha256, shard_edge=shard_edge,
                        _fault_inject=_fault_inject)


def ingest_bytes(payload: bytes, *, source_label: str, root: Path, product: dict,
                 expected_sha256: str, shard_edge: int | str | None,
                 _fault_inject: Callable[[str], None] | None = None) -> dict:
    """Stage, verify and commit one in-memory Visual Quad without a TIFF artifact."""
    actual_sha = hashlib.sha256(payload).hexdigest()
    if actual_sha != expected_sha256:
        raise ValueError("Source SHA256 differs from the frozen inventory")
    header, profile = _inspect_source(payload)
    if shard_edge == "native":
        shard_edge = int(header["width"])
    if shard_edge is not None and (not isinstance(shard_edge, int) or shard_edge % 512):
        raise ValueError("shard_edge must be native, None, or a multiple of 512")
    grid_id = _source_grid(header)
    layout_id = _layout_id(shard_edge)
    month, year, slot = product["month"], int(product["month"][:4]), int(product["month"][5:]) - 1
    source_id = _digest([product["series_id"], product["mosaic_id"], product["quad_id"], actual_sha])
    logical_id = _digest([product["series_id"], product["quad_id"], grid_id, month, "image"])
    representation_id = _digest([source_id, logical_id, layout_id])
    annual = Path("cubes") / product["series_id"] / grid_id / layout_id / product["quad_id"] / f"{year}.zarr"
    lock = root / "locks" / f"{product['series_id']}_{grid_id}_{layout_id}_{product['quad_id']}_{year}.lock"
    with _store_lock(lock):
        db = _database(root)
        try:
            present = db.execute("SELECT store_id FROM b0_representations WHERE representation_id=?",
                                 (representation_id,)).fetchone()
            if present:
                abandoned = root / "staging" / f"{representation_id}.zarr"
                if abandoned.exists():
                    shutil.rmtree(abandoned)
                return {"status": "reused", "representation_id": representation_id,
                        "source_bytes": len(payload), "layout_id": layout_id}
            active = db.execute("SELECT 1 FROM b0_active_representations WHERE logical_id=?", (logical_id,)).fetchone()
            revision = bool(active)
        finally:
            db.close()
        relative = (Path("revisions") / product["series_id"] / grid_id / layout_id /
                    product["quad_id"] / month / f"{representation_id[:20]}.zarr") if revision else annual
        target = root / relative
        staging = root / "staging" / f"{representation_id}.zarr"
        _check_store_path(staging)
        _check_store_path(target)
        if staging.exists():
            shutil.rmtree(staging)
        arrays = _create_store(staging, header=header, series_id=product["series_id"],
                               quad_id=product["quad_id"], grid_id=grid_id, year=year,
                               layout_id=layout_id, shard_edge=shard_edge, revision=revision)
        chunk_manifest, windows = _write_source(payload, staging, arrays, slot, shard_edge)
        if _fault_inject:
            _fault_inject("after_stage_write")
        verification = _verify(staging, payload, slot)
        if not verification["passed"]:
            raise RuntimeError("B0 staged pixels differ from the source")
        if _fault_inject:
            _fault_inject("after_verify")
        target.parent.mkdir(parents=True, exist_ok=True)
        if revision:
            if target.exists():
                recovered = _verify(target, payload, slot)
                if not recovered["passed"]:
                    raise RuntimeError(f"Uncommitted revision target differs: {target}")
                shutil.rmtree(staging)
            else:
                staging.replace(target)
        else:
            _create_store(target, header=header, series_id=product["series_id"],
                          quad_id=product["quad_id"], grid_id=grid_id, year=year,
                          layout_id=layout_id, shard_edge=shard_edge, revision=False)
            for staged in staging.glob("image/*/c.*"):
                destination = target / staged.relative_to(staging)
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.exists():
                    if hashlib.sha256(destination.read_bytes()).digest() != hashlib.sha256(staged.read_bytes()).digest():
                        raise RuntimeError(f"Uncommitted destination differs: {destination}")
                else:
                    os.link(staged, destination)
        if _fault_inject:
            _fault_inject("after_publish")
        manifest_path = root / "provenance" / f"{representation_id}.json"
        manifest = {"schema_version": 1, "representation_id": representation_id,
                    "logical_id": logical_id, "layout_id": layout_id, "grid_id": grid_id,
                    "store_path": relative.as_posix(), "slot": slot, "product": product,
                    "source_path": source_label, "source_sha256": actual_sha,
                    "source_bytes": len(payload), "header": header, "profile": profile,
                    "chunks": chunk_manifest, "windows_written": windows, "verification": verification}
        write_json(manifest_path, manifest)
        store_id = _digest([relative.as_posix(), grid_id, layout_id])
        db = _database(root)
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO b0_sources VALUES (?,?,?,?,?,?,?,?)",
                       (source_id, product["series_id"], product["mosaic_id"], product["quad_id"],
                        month, actual_sha, len(payload), json.dumps(header, sort_keys=True)))
            db.execute("INSERT OR IGNORE INTO b0_stores VALUES (?,?,?,?,?,?,?,?)",
                       (store_id, relative.as_posix(), product["series_id"], product["quad_id"],
                        grid_id, year, layout_id, int(revision)))
            db.execute("""INSERT INTO b0_representations
                (representation_id,logical_id,source_id,store_id,series_id,mosaic_id,quad_id,grid_id,
                 component,month,slot,layout_id,manifest_path) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (representation_id, logical_id, source_id, store_id, product["series_id"],
                        product["mosaic_id"], product["quad_id"], grid_id, "image", month, slot,
                        layout_id, manifest_path.relative_to(root).as_posix()))
            db.execute("""INSERT INTO b0_active_representations VALUES (?,?) ON CONFLICT(logical_id)
                        DO UPDATE SET representation_id=excluded.representation_id""",
                       (logical_id, representation_id))
            db.commit()
        finally:
            db.close()
        if _fault_inject:
            _fault_inject("after_sql_commit")
        if staging.exists():
            shutil.rmtree(staging)
        return {"status": "committed", "representation_id": representation_id,
                "store_path": relative.as_posix(), "slot": slot, "grid_id": grid_id,
                "layout_id": layout_id, "source_bytes": len(payload), **verification}


def resolve_active(root: Path, *, series_id: str, quad_id: str, month: str,
                   layout_id: str) -> dict:
    uri = (root / "operations.sqlite").as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    try:
        rows = db.execute("""SELECT r.*,s.store_path FROM b0_active_representations a
            JOIN b0_representations r USING(representation_id) JOIN b0_stores s USING(store_id)
            WHERE r.series_id=? AND r.quad_id=? AND r.month=? AND r.layout_id=? AND r.component='image'""",
                          (series_id, quad_id, month, layout_id)).fetchall()
    finally:
        db.close()
    if len(rows) != 1:
        raise KeyError(f"Expected one committed representation, found {len(rows)}")
    return dict(rows[0])


def active_representations(root: Path) -> list[dict]:
    """List committed B0 image representations; an unrelated/empty root is empty."""
    database = root / "operations.sqlite"
    if not database.exists():
        return []
    db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='b0_active_representations'").fetchone()
        if not exists:
            return []
        return [dict(row) for row in db.execute("""SELECT r.*,s.store_path
            FROM b0_active_representations a JOIN b0_representations r USING(representation_id)
            JOIN b0_stores s USING(store_id) WHERE r.component='image'
            ORDER BY r.series_id,r.quad_id,r.month""")]
    finally:
        db.close()


def verify_active_representations(root: Path) -> list[dict]:
    """Verify full window coverage and ingestion hashes for all active B0 images."""
    imagecodecs_zarr.register_codecs()
    results = []
    for row in active_representations(root):
        checked = 0
        errors = []
        try:
            manifest = json.loads((root / row["manifest_path"]).read_text(encoding="utf-8"))
            group = zarr.open_group(str(root / row["store_path"]), mode="r")["image"]
            height, width = manifest["header"]["height"], manifest["header"]["width"]
            expected_windows = ((height + 511) // 512) * ((width + 511) // 512)
            for name in ARRAY_NAMES:
                windows = [entry for entry in manifest["chunks"][name] if "pixel_row" in entry]
                if len(windows) != expected_windows:
                    errors.append(f"{name}:coverage={len(windows)}/{expected_windows}")
                    continue
                for window in windows:
                    r, c = window["pixel_row"], window["pixel_col"]
                    values = np.asarray(group[name][int(row["slot"]), r:min(r + 512, height),
                                                    c:min(c + 512, width)])
                    checked += 1
                    if hashlib.sha256(values.tobytes()).hexdigest() != window["pixel_sha256"]:
                        errors.append(f"{name}@{r},{c}")
        except (OSError, KeyError, ValueError) as error:
            errors.append(f"unreadable:{type(error).__name__}")
        results.append({"representation_id": row["representation_id"],
                        "series_id": row["series_id"], "mosaic_id": row["mosaic_id"],
                        "quad_id": row["quad_id"], "month": row["month"],
                        "status": "verified" if not errors else "corrupt",
                        "windows_checked": checked, "errors": errors})
    return results


def read_rgba(root: Path, resolved: dict, row: int, col: int, height: int, width: int) -> np.ndarray:
    """ReferenceReader: official Zarr indexing over a resolved committed representation."""
    imagecodecs_zarr.register_codecs()
    store = IndexCacheLocalStore(root / resolved["store_path"], index_cache=shared_index_cache())
    group = zarr.open_group(store=store, mode="r")["image"]
    slot = int(resolved["slot"])
    return np.stack([np.asarray(group[f"band_{band}"][slot, row:row + height, col:col + width])
                     for band in range(1, 5)], axis=-1)
