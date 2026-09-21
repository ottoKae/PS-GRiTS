"""Bounded A/B benchmark for Planet monthly Quad pixel Zarr layouts.

The script never modifies the production archive. It consumes verified original
Quad TIFFs, writes self-contained candidate Zarr stores, verifies every pixel,
and records comparable storage/read results.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import random
import statistics
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import imagecodecs
import imagecodecs.zarr as imagecodecs_zarr
import numpy as np
import rasterio
import tifffile
import zarr
from PIL import Image
from rasterio.windows import Window
from zarr.codecs import BloscCodec, Delta
from zarr.core.buffer import default_buffer_prototype
from zarr.core.buffer.cpu import Buffer
from zarr.storage import LocalStore


SERIES_ID = "431b62a0-eaf9-45e7-acf1-d58278176d52"
STAGE1_KEYS = {
    ("572-1019", "2025-12"),
    ("572-1019", "2026-01"),
    ("572-1019", "2026-02"),
    ("1145-2039", "2016-01"),
    ("1145-2039", "2017-06"),
    ("572-1019", "2017-07"),
    ("568-1019", "2017-09"),
    ("573-1024", "2026-08"),
}


def month_range(start: str, end: str) -> list[str]:
    year, month = map(int, start.split("-"))
    end_year, end_month = map(int, end.split("-"))
    result = []
    while (year, month) <= (end_year, end_month):
        result.append(f"{year:04d}-{month:02d}")
        month += 1
        if month == 13:
            year += 1
            month = 1
    return result


STAGE2_KEYS = (
    {("572-1019", month) for month in month_range("2024-01", "2026-08")}
    | {("573-1024", month) for month in month_range("2025-09", "2026-08")}
    | {
        ("1145-2039", "2016-01"),
        ("1145-2039", "2017-06"),
        ("572-1019", "2017-07"),
        ("568-1019", "2017-09"),
    }
)
ARRAY_NAMES = tuple(
    [f"band_{index}" for index in range(1, 5)]
    + [f"mask_{index}" for index in range(1, 5)]
)
RGB_NAMES = {"band_1", "band_2", "band_3"}
SEED = 20260920


@dataclass(frozen=True)
class Source:
    month: str
    quad_id: str
    mosaic_id: str
    path: Path
    receipt: Path
    source_bytes: int
    source_sha256: str


@dataclass(frozen=True)
class Candidate:
    name: str
    kind: str
    serializer: str = ""
    shards: tuple[int, int, int] | None = None


CANDIDATES = (
    Candidate("a0_delta_zstd3_c512", "decoded"),
    Candidate("a1_delta_zstd3_c512_s2048", "decoded", shards=(1, 2048, 2048)),
    Candidate("a2_jpegxl_lossless_c512", "decoded", serializer="jpegxl"),
    Candidate("a2_png_c512", "decoded", serializer="png"),
    Candidate("b0_original_jpeg_chunks", "jpeg_chunks"),
    Candidate(
        "b1_original_jpeg_chunks_s2048",
        "jpeg_shards",
        shards=(1, 2048, 2048),
    ),
)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = sorted({key for row in rows for key in row}) if rows else []
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def directory_metrics(path: Path) -> dict:
    files = [item for item in path.rglob("*") if item.is_file()]
    return {"bytes": sum(item.stat().st_size for item in files), "files": len(files)}


def percentile(values: list[float], quantile: float) -> float:
    if not values:
        return float("nan")
    return float(np.percentile(np.asarray(values), quantile))


def peak_rss_bytes() -> int | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        process = kernel32.GetCurrentProcess()
        get_memory = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
        get_memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        get_memory.restype = wintypes.BOOL
        if not get_memory(process, ctypes.byref(counters), counters.cb):
            return None
        return int(counters.PeakWorkingSetSize)
    except (AttributeError, OSError):
        return None


def discover_sources(
    root: Path, limit: int | None, requested_keys: set[tuple[str, str]]
) -> list[Source]:
    sources: list[Source] = []
    for receipt_path in root.rglob("*.json"):
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        key = (str(receipt.get("quad_id", "")), str(receipt.get("month", "")))
        if key not in requested_keys or receipt.get("status") != "downloaded":
            continue
        relative = receipt.get("path")
        source_path = root.parent / relative if relative else receipt_path.with_suffix(".tif")
        if not source_path.is_file():
            raise FileNotFoundError(f"Receipt source is missing: {source_path}")
        actual_bytes = source_path.stat().st_size
        actual_sha = sha256_file(source_path)
        if actual_bytes != int(receipt["source_bytes"]):
            raise RuntimeError(f"Source length mismatch: {source_path}")
        if actual_sha != receipt["sha256"]:
            raise RuntimeError(f"Source SHA256 mismatch: {source_path}")
        sources.append(
            Source(
                month=key[1],
                quad_id=key[0],
                mosaic_id=str(receipt["mosaic_id"]),
                path=source_path,
                receipt=receipt_path,
                source_bytes=actual_bytes,
                source_sha256=actual_sha,
            )
        )
    sources.sort(key=lambda source: (source.quad_id, source.month))
    unique = {(source.quad_id, source.month) for source in sources}
    if len(unique) != len(sources):
        raise RuntimeError("Duplicate source receipts found")
    if limit is not None:
        sources = sources[:limit]
    if not sources:
        raise RuntimeError(f"No Stage-I TIFF sources found below {root}")
    return sources


def inspect_source(source: Source) -> dict:
    with tifffile.TiffFile(source.path) as tif:
        page = tif.pages[0]
        tables = bytes(page.tags["JPEGTables"].value)
        row = {
            "month": source.month,
            "quad_id": source.quad_id,
            "mosaic_id": source.mosaic_id,
            "path": str(source.path),
            "source_bytes": source.source_bytes,
            "source_sha256": source.source_sha256,
            "pages": len(tif.pages),
            "shape": list(page.shape),
            "dtype": str(page.dtype),
            "compression": int(page.compression),
            "planarconfig": int(page.planarconfig),
            "photometric": int(page.photometric),
            "tile_height": page.tilelength,
            "tile_width": page.tilewidth,
            "tile_count": len(page.dataoffsets),
            "samples_per_pixel": page.samplesperpixel,
            "jpegtables_bytes": len(tables),
            "jpegtables_sha256": hashlib.sha256(tables).hexdigest(),
            "encoded_base_tiles_bytes": int(sum(page.databytecounts)),
        }
    with rasterio.open(source.path) as dataset:
        row.update(
            crs=str(dataset.crs),
            transform=list(dataset.transform)[:6],
            width=dataset.width,
            height=dataset.height,
            count=dataset.count,
            block_shapes=[list(shape) for shape in dataset.block_shapes],
        )
    expected_tiles = 4 * ((row["height"] + 511) // 512) * ((row["width"] + 511) // 512)
    if row["shape"][0] != 4 or row["tile_count"] != expected_tiles:
        raise RuntimeError(f"Unsupported Stage-I TIFF layout: {source.path}")
    if row["compression"] != 7 or row["planarconfig"] != 2:
        raise RuntimeError(f"B0 requires JPEG planar-separate TIFF: {source.path}")
    if (row["tile_height"], row["tile_width"]) != (512, 512):
        raise RuntimeError(f"B0 requires 512-square tiles: {source.path}")
    return row


def materialize_jpeg(tables: bytes, encoded_tile: bytes) -> bytes:
    """Make a TIFF abbreviated JPEG tile independently decodable, without re-encoding."""
    if not tables.startswith(b"\xff\xd8") or not tables.endswith(b"\xff\xd9"):
        raise RuntimeError("Unsupported TIFF JPEGTables markers")
    if not encoded_tile.startswith(b"\xff\xd8") or not encoded_tile.endswith(b"\xff\xd9"):
        raise RuntimeError("Unsupported abbreviated JPEG tile markers")
    return tables[:-2] + encoded_tile[2:]


def jpeg_chunk_manifest(sources: list[Source]) -> list[dict]:
    rows = []
    for source in sources:
        with tifffile.TiffFile(source.path) as tif, source.path.open("rb") as handle:
            page = tif.pages[0]
            tables = bytes(page.tags["JPEGTables"].value)
            tiles_per_band = len(page.dataoffsets) // int(page.samplesperpixel)
            for band_index in range(3):
                for tile_position in range(tiles_per_band):
                    offset_index = band_index * tiles_per_band + tile_position
                    handle.seek(page.dataoffsets[offset_index])
                    raw = handle.read(page.databytecounts[offset_index])
                    standalone = materialize_jpeg(tables, raw)
                    rows.append(
                        {
                            "month": source.month,
                            "quad_id": source.quad_id,
                            "source_sha256": source.source_sha256,
                            "band": band_index + 1,
                            "tile_position": tile_position,
                            "raw_bytes": len(raw),
                            "raw_sha256": hashlib.sha256(raw).hexdigest(),
                            "jpegtables_bytes": len(tables),
                            "jpegtables_sha256": hashlib.sha256(tables).hexdigest(),
                            "standalone_bytes": len(standalone),
                            "standalone_sha256": hashlib.sha256(standalone).hexdigest(),
                        }
                    )
    return rows


def create_store(path: Path, sources: list[Source], candidate: Candidate, tables: bytes | None):
    with rasterio.open(sources[0].path) as first:
        height, width = first.height, first.width
        transform = list(first.transform)[:6]
        crs = str(first.crs)
    for source in sources[1:]:
        with rasterio.open(source.path) as dataset:
            if (dataset.height, dataset.width, str(dataset.crs), list(dataset.transform)[:6]) != (
                height,
                width,
                crs,
                transform,
            ):
                raise RuntimeError(f"One Quad has incompatible monthly grids: {source.quad_id}")
    root = zarr.open_group(str(path), mode="w", zarr_format=3)
    root.attrs.update(
        {
            "archive_format": "psgrits-zarr-ab-v1",
            "candidate": candidate.name,
            "series_id": SERIES_ID,
            "quad_id": sources[0].quad_id,
            "crs": crs,
            "transform": transform,
            "months": [source.month for source in sources],
            "source_sha256": [source.source_sha256 for source in sources],
        }
    )
    root.create_array(
        "time",
        data=np.asarray([np.datetime64(f"{source.month}-01", "D") for source in sources]),
        chunks=(len(sources),),
        dimension_names=("time",),
    )
    image = root.require_group("image")
    arrays = {}
    for name in ARRAY_NAMES:
        rgb = name in RGB_NAMES
        kwargs: dict = {
            "shape": (len(sources), height, width),
            "chunks": (1, 512, 512),
            "dtype": "uint8",
            "fill_value": 0,
            "dimension_names": ("time", "y", "x"),
        }
        if candidate.shards:
            kwargs["shards"] = candidate.shards
        if candidate.kind in {"jpeg_chunks", "jpeg_shards"} and rgb:
            kwargs.update(serializer=imagecodecs_zarr.Jpeg(), compressors=[])
        elif candidate.serializer == "jpegxl" and rgb:
            kwargs.update(
                serializer=imagecodecs_zarr.Jpegxl(lossless=True, effort=7), compressors=[]
            )
        elif candidate.serializer == "png" and rgb:
            kwargs.update(serializer=imagecodecs_zarr.Png(level=6), compressors=[])
        else:
            kwargs.update(
                filters=[Delta(dtype="uint8")] if rgb else [],
                compressors=[
                    BloscCodec(
                        cname="zstd",
                        clevel=3,
                        shuffle="noshuffle" if rgb else "bitshuffle",
                    )
                ],
            )
        arrays[name] = image.create_array(name, **kwargs)
    return root, arrays


def read_window(dataset, row: int, col: int, height: int, width: int):
    window = Window(col, row, width, height)
    return dataset.read((1, 2, 3, 4), window=window), dataset.read_masks(
        (1, 2, 3, 4), window=window
    )


def build_decoded_candidate(
    sources: list[Source], candidate: Candidate, path: Path, arrays: dict
) -> int:
    verified_windows = 0
    step = 2048 if candidate.shards else 512
    for time_index, source in enumerate(sources):
        with rasterio.open(source.path) as dataset:
            for row in range(0, dataset.height, step):
                for col in range(0, dataset.width, step):
                    height = min(step, dataset.height - row)
                    width = min(step, dataset.width - col)
                    bands, masks = read_window(dataset, row, col, height, width)
                    region = (
                        time_index,
                        slice(row, row + height),
                        slice(col, col + width),
                    )
                    for index in range(4):
                        arrays[f"band_{index + 1}"][region] = bands[index]
                        arrays[f"mask_{index + 1}"][region] = masks[index]
                    verified_windows += 1
    return verified_windows


def build_b0_candidate(sources: list[Source], path: Path, arrays: dict) -> int:
    store = LocalStore(path)
    verified_windows = 0
    for time_index, source in enumerate(sources):
        with tifffile.TiffFile(source.path) as tif, source.path.open("rb") as handle, rasterio.open(
            source.path
        ) as dataset:
            page = tif.pages[0]
            tables = bytes(page.tags["JPEGTables"].value)
            tile_rows = (dataset.height + 511) // 512
            tile_cols = (dataset.width + 511) // 512
            tiles_per_band = tile_rows * tile_cols
            for tile_position in range(tiles_per_band):
                row = tile_position // tile_cols
                col = tile_position % tile_cols
                for band_index in range(3):
                    offset_index = band_index * tiles_per_band + tile_position
                    handle.seek(page.dataoffsets[offset_index])
                    encoded = materialize_jpeg(
                        tables, handle.read(page.databytecounts[offset_index])
                    )
                    key = f"image/band_{band_index + 1}/c/{time_index}/{row}/{col}"
                    store.set_sync(key, Buffer.from_bytes(encoded))
                window = Window(col * 512, row * 512, 512, 512)
                alpha = dataset.read(4, window=window)
                masks = dataset.read_masks((1, 2, 3, 4), window=window)
                region = (
                    time_index,
                    slice(row * 512, (row + 1) * 512),
                    slice(col * 512, (col + 1) * 512),
                )
                arrays["band_4"][region] = alpha
                for index in range(4):
                    arrays[f"mask_{index + 1}"][region] = masks[index]
                verified_windows += 1
    return verified_windows


def build_b1_candidate(sources: list[Source], path: Path, arrays: dict) -> int:
    """Assemble shards from original JPEG chunks without pixel re-encoding."""
    store = LocalStore(path)
    verified_windows = 0
    for time_index, source in enumerate(sources):
        with tifffile.TiffFile(source.path) as tif, source.path.open("rb") as handle, rasterio.open(
            source.path
        ) as dataset:
            page = tif.pages[0]
            tables = bytes(page.tags["JPEGTables"].value)
            tile_rows = (dataset.height + 511) // 512
            tile_cols = (dataset.width + 511) // 512
            tiles_per_band = tile_rows * tile_cols
            shard_rows = (tile_rows + 3) // 4
            shard_cols = (tile_cols + 3) // 4
            for shard_row in range(shard_rows):
                for shard_col in range(shard_cols):
                    for band_index in range(3):
                        shard_chunks = {}
                        for inner_row in range(4):
                            tile_row = shard_row * 4 + inner_row
                            if tile_row >= tile_rows:
                                continue
                            for inner_col in range(4):
                                tile_col = shard_col * 4 + inner_col
                                if tile_col >= tile_cols:
                                    continue
                                tile_position = tile_row * tile_cols + tile_col
                                offset_index = band_index * tiles_per_band + tile_position
                                handle.seek(page.dataoffsets[offset_index])
                                encoded = materialize_jpeg(
                                    tables, handle.read(page.databytecounts[offset_index])
                                )
                                shard_chunks[(0, inner_row, inner_col)] = Buffer.from_bytes(encoded)
                        codec = arrays[f"band_{band_index + 1}"].metadata.codecs[0]
                        encoded_shard = codec._encode_shard_dict_sync(
                            shard_chunks,
                            (1, 4, 4),
                            default_buffer_prototype(),
                        )
                        if encoded_shard is None:
                            raise RuntimeError("Unexpected empty JPEG shard")
                        key = (
                            f"image/band_{band_index + 1}/c/"
                            f"{time_index}/{shard_row}/{shard_col}"
                        )
                        store.set_sync(key, encoded_shard)

                    row = shard_row * 2048
                    col = shard_col * 2048
                    height = min(2048, dataset.height - row)
                    width = min(2048, dataset.width - col)
                    bands, masks = read_window(dataset, row, col, height, width)
                    region = (
                        time_index,
                        slice(row, row + height),
                        slice(col, col + width),
                    )
                    arrays["band_4"][region] = bands[3]
                    for index in range(4):
                        arrays[f"mask_{index + 1}"][region] = masks[index]
                    verified_windows += 1
    return verified_windows


def verify_candidate(sources: list[Source], arrays: dict) -> dict:
    checked = mismatches = 0
    for time_index, source in enumerate(sources):
        with rasterio.open(source.path) as dataset:
            for row in range(0, dataset.height, 512):
                for col in range(0, dataset.width, 512):
                    bands, masks = read_window(dataset, row, col, 512, 512)
                    region = (
                        time_index,
                        slice(row, row + 512),
                        slice(col, col + 512),
                    )
                    for index in range(4):
                        actual_band = np.asarray(arrays[f"band_{index + 1}"][region])
                        actual_mask = np.asarray(arrays[f"mask_{index + 1}"][region])
                        mismatches += int(np.count_nonzero(actual_band != bands[index]))
                        mismatches += int(np.count_nonzero(actual_mask != masks[index]))
                        checked += actual_band.size + actual_mask.size
    return {"pixels_checked": checked, "mismatched_values": mismatches, "passed": mismatches == 0}


def fixed_requests(
    count: int, size: int, times: int, height: int, width: int
) -> list[tuple[int, int, int]]:
    randomizer = random.Random(SEED + size)
    maximum_row = height - size
    maximum_col = width - size
    return [
        (
            randomizer.randrange(times),
            randomizer.randrange(maximum_row + 1),
            randomizer.randrange(maximum_col + 1),
        )
        for _ in range(count)
    ]


def benchmark_candidate(path: Path, preview_root: Path) -> list[dict]:
    rows: list[dict] = []
    started = time.perf_counter()
    root = zarr.open_group(str(path), mode="r")
    arrays = [root[f"image/band_{index}"] for index in range(1, 5)]
    height, width = arrays[0].shape[-2:]
    rows.append({"task": "resolver_open", "iteration": 0, "seconds": time.perf_counter() - started})
    for size in (256, 512, 1024):
        samples = []
        for iteration, (time_index, row, col) in enumerate(
            fixed_requests(30, size, arrays[0].shape[0], height, width)
        ):
            started = time.perf_counter()
            rgba = np.stack(
                [np.asarray(array[time_index, row : row + size, col : col + size]) for array in arrays],
                axis=-1,
            )
            elapsed = time.perf_counter() - started
            samples.append(elapsed)
            if iteration == 0 and size == 1024:
                preview_root.mkdir(parents=True, exist_ok=True)
                Image.fromarray(rgba, mode="RGBA").save(
                    preview_root / f"{path.parent.name}__{path.name}.png"
                )
        rows.append(
            {
                "task": f"rgba_{size}",
                "iteration": "summary",
                "seconds_p50": statistics.median(samples),
                "seconds_p95": percentile(samples, 95),
                "requests": len(samples),
            }
        )
    batch_samples = []
    requests = fixed_requests(16, 256, arrays[0].shape[0], height, width)
    for _ in range(5):
        started = time.perf_counter()
        batch = np.stack(
            [
                np.stack(
                    [np.asarray(array[t, row : row + 256, col : col + 256]) for array in arrays[:3]],
                    axis=0,
                )
                for t, row, col in requests
            ],
            axis=0,
        ).astype(np.float32)
        batch /= 255.0
        if batch.shape != (16, 3, 256, 256):
            raise RuntimeError("Unexpected model batch shape")
        batch_samples.append(time.perf_counter() - started)
    rows.append(
        {
            "task": "model_rgb_nchw_16x256",
            "iteration": "summary",
            "seconds_p50": statistics.median(batch_samples),
            "seconds_p95": percentile(batch_samples, 95),
            "requests": len(batch_samples),
        }
    )
    return rows


def environment_snapshot() -> dict:
    return {
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python": sys.version,
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "packages": {
            "numpy": np.__version__,
            "rasterio": rasterio.__version__,
            "zarr": zarr.__version__,
            "tifffile": tifffile.__version__,
            "imagecodecs": imagecodecs.__version__,
        },
        "seed": SEED,
        "argv": sys.argv,
    }


def run(args: argparse.Namespace) -> int:
    imagecodecs_zarr.register_codecs()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if args.source_plan:
        plan = json.loads(args.source_plan.read_text(encoding="utf-8"))
        requested_keys = {
            (str(product["quad_id"]), str(product["month"]))
            for product in plan["products"]
        }
    else:
        requested_keys = set(STAGE1_KEYS)
    sources = discover_sources(args.source_root.resolve(), args.limit, requested_keys)
    inspections = [inspect_source(source) for source in sources]
    by_quad: dict[str, list[Source]] = defaultdict(list)
    for source in sources:
        by_quad[source.quad_id].append(source)

    write_json(output / "environment.json", environment_snapshot())
    write_json(output / "source_manifest.json", [source.__dict__ | {"path": str(source.path), "receipt": str(source.receipt)} for source in sources])
    write_csv(output / "source_inspection.csv", inspections)
    write_csv(output / "jpeg_chunk_manifest.csv", jpeg_chunk_manifest(sources))

    summaries: list[dict] = []
    benchmarks: list[dict] = []
    selected_candidates = [
        candidate
        for candidate in CANDIDATES
        if not args.candidate or candidate.name in args.candidate
    ]
    unknown = set(args.candidate or ()) - {candidate.name for candidate in CANDIDATES}
    if unknown:
        raise ValueError(f"Unknown candidate(s): {sorted(unknown)}")
    for candidate in selected_candidates:
        candidate_root = output / "candidates" / candidate.name
        started = time.perf_counter()
        summary = {
            "candidate": candidate.name,
            "kind": candidate.kind,
            "source_count": len(sources),
            "source_bytes": sum(source.source_bytes for source in sources),
            "state": "failed",
        }
        try:
            total_windows = total_checked = total_mismatches = total_bytes = total_files = 0
            for quad_id, quad_sources in sorted(by_quad.items()):
                quad_path = candidate_root / f"{quad_id}.zarr"
                with tifffile.TiffFile(quad_sources[0].path) as tif:
                    tables = bytes(tif.pages[0].tags["JPEGTables"].value)
                _, arrays = create_store(quad_path, quad_sources, candidate, tables)
                if candidate.kind == "jpeg_chunks":
                    total_windows += build_b0_candidate(quad_sources, quad_path, arrays)
                elif candidate.kind == "jpeg_shards":
                    total_windows += build_b1_candidate(quad_sources, quad_path, arrays)
                else:
                    total_windows += build_decoded_candidate(
                        quad_sources, candidate, quad_path, arrays
                    )
                verification = verify_candidate(quad_sources, arrays)
                total_checked += int(verification["pixels_checked"])
                total_mismatches += int(verification["mismatched_values"])
                metrics = directory_metrics(quad_path)
                total_bytes += metrics["bytes"]
                total_files += metrics["files"]
                if verification["passed"]:
                    for row in benchmark_candidate(quad_path, output / "quicklooks"):
                        benchmarks.append({"candidate": candidate.name, "quad_id": quad_id, **row})
            summary.update(
                windows_written=total_windows,
                pixels_checked=total_checked,
                mismatched_values=total_mismatches,
                passed=total_mismatches == 0,
                bytes=total_bytes,
                files=total_files,
            )
            summary["build_seconds"] = time.perf_counter() - started
            summary["peak_rss_bytes"] = peak_rss_bytes()
            summary["state"] = "passed" if total_mismatches == 0 else "failed_integrity"
        except Exception as error:
            summary["error_type"] = type(error).__name__
            summary["error"] = str(error)
            summary["build_seconds"] = time.perf_counter() - started
        summaries.append(summary)
        write_csv(output / "candidate_summary.csv", summaries)
        write_csv(output / "benchmarks.csv", benchmarks)
        print(json.dumps(summary, ensure_ascii=False), flush=True)

    passed = [row for row in summaries if row["state"] == "passed"]
    decision = {
        "status": "partial" if len(sources) < len(requested_keys) else "complete",
        "sources_available": len(sources),
        "sources_required": len(requested_keys),
        "passed_candidates": [row["candidate"] for row in passed],
        "failed_candidates": [row["candidate"] for row in summaries if row["state"] != "passed"],
        "eligible_for_next_stage": len(sources) == len(requested_keys) and bool(passed),
        "note": "Candidate selection still follows the frozen thresholds in docs/cog_download.md.",
    }
    write_json(output / "decision.json", decision)
    print(json.dumps(decision, ensure_ascii=False), flush=True)
    return 0 if passed else 2


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument(
        "--source-root",
        type=Path,
        default=Path(r"D:\PlanetScope_plot_validation\FC001_all_quads_cog_20260919\cog"),
    )
    result.add_argument(
        "--output",
        type=Path,
        default=Path(r"D:\PlanetScope_plot_validation\PSGRiTS_zarr_ab\pilot_20260920_v1"),
    )
    result.add_argument("--limit", type=int)
    result.add_argument("--candidate", action="append")
    result.add_argument("--source-plan", type=Path)
    return result


if __name__ == "__main__":
    raise SystemExit(run(parser().parse_args()))
