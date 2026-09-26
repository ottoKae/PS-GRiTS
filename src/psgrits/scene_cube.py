"""Immutable, bounded PSScene grid segments and a recoverable Parquet index."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from itertools import product
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3

from .basemap_archive import _inside
from .cube import _store_lock
from .scene_archive import _atomic_json, file_sha256
from .scene_products import digest

FORMAT = {"format": "psgrits-scene-cube-segments", "schema_version": 1}
SEGMENT_FORMAT = {"format": "psgrits-scene-cube-segment", "schema_version": 1}
RECORD_STRINGS = ("slice_id", "source_observation_id", "scene_key", "profile", "cube_product_id",
                  "target_grid_id", "grid_family_id", "tile_id", "store_path", "metadata_sha256",
                  "source_image_sha256", "source_archive_id")


def _check_root(root: Path, *, create: bool = False) -> bool:
    root = Path(root)
    marker = root / "scene-cube.json"
    if marker.exists():
        if json.loads(marker.read_text(encoding="utf-8")) != FORMAT:
            raise ValueError("Unsupported Scenes cube root")
        return True
    if any((root / name).exists() for name in ("archive.json", "operations.sqlite", "basemap-archive.json",
                                               "basemap.sqlite", "cubes", "scene-cube.sqlite", "index")):
        raise ValueError("Scenes cubes require a separate empty output root")
    if create:
        _atomic_json(marker, FORMAT)
    return False


def _relative(row: dict) -> str:
    return (Path("cubes") / row["cube_product_id"][:16] / row["target_grid_id"][:16] /
            (row["slice_id"] + ".zarr")).as_posix()


def _connect(root: Path):
    db = sqlite3.connect(root / "scene-cube.sqlite", timeout=30)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS slices (slice_id TEXT PRIMARY KEY, record_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS memberships (
            slice_id TEXT NOT NULL, membership_id TEXT NOT NULL, record_json TEXT NOT NULL,
            PRIMARY KEY(slice_id, membership_id));
    """)
    return db


def records(root: Path) -> list[dict]:
    root = Path(root)
    if not _check_root(root) or not (root / "scene-cube.sqlite").exists():
        return []
    with closing(sqlite3.connect((root / "scene-cube.sqlite").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT record_json FROM slices ORDER BY slice_id")]


def slices_schema():
    import pyarrow as pa
    return pa.schema([(field, pa.string()) for field in RECORD_STRINGS] + [
        ("acquired_utc", pa.timestamp("us", tz="UTC")),
        ("source_plan_ids", pa.list_(pa.string())), ("plot_ids", pa.list_(pa.string())),
        ("membership_keys", pa.list_(pa.string()))])


def publish_index(root: Path) -> Path:
    """Republish committed ledger rows, including after a prior publication failure."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    from .scene_reader import _utc
    root = Path(root)
    # ponytail: serialize writers and publishers; split by product only if throughput demands it.
    with _store_lock(root / "locks" / "scene-cube.lock"):
        _check_root(root, create=True)
        with closing(_connect(root)) as db:
            db.execute("BEGIN")
            rows = [json.loads(row[0]) for row in db.execute("SELECT record_json FROM slices ORDER BY slice_id")]
            memberships = [json.loads(row[0]) for row in db.execute("SELECT record_json FROM memberships")]
        by_slice = {}
        for membership in memberships:
            by_slice.setdefault(membership["slice_id"], []).append(membership)
        table_rows = []
        for row in rows:
            linked = by_slice.get(row["slice_id"], [])
            table_rows.append({**row, "acquired_utc": _utc(row["acquired_utc"]),
                               "source_plan_ids": sorted({m["source_plan_id"] for m in linked}),
                               "plot_ids": sorted({m["plot_id"] for m in linked if m.get("plot_id")}),
                               "membership_keys": sorted({json.dumps([m["source_plan_id"], m["plot_id"]],
                                                          ensure_ascii=False, separators=(",", ":"))
                                                          for m in linked if m.get("plot_id")})})
        table = pa.Table.from_pylist(table_rows, schema=slices_schema())
        generation = digest([rows, sorted(memberships, key=digest)])
        target = root / "index" / "snapshots" / generation
        if target.exists():
            manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
            if (file_sha256(target / "slices.parquet") != manifest["parquet_sha256"]
                    or not pq.read_table(target / "slices.parquet").equals(table)
                    or file_sha256(target / "manifest.json") != (target / "manifest.sha256").read_text().strip()):
                raise ValueError("Existing immutable cube index changed")
        else:
            staging = root / "index" / "snapshots" / (generation + ".writing")
            _remove_staging(root, staging)
            staging.mkdir(parents=True)
            pq.write_table(table, staging / "slices.parquet", compression="zstd", row_group_size=4096)
            _atomic_json(staging / "manifest.json", {
                "format": "psgrits-scene-cube-index", "schema_version": 1,
                "generation": generation, "rows": table.num_rows,
                "parquet_sha256": file_sha256(staging / "slices.parquet")})
            (staging / "manifest.sha256").write_text(file_sha256(staging / "manifest.json") + "\n", encoding="ascii")
            os.rename(staging, target)
        _atomic_json(root / "index" / "CURRENT.json", {
            "generation": generation, "manifest_sha256": file_sha256(target / "manifest.json")})
        return target


def _remove_staging(root: Path, path: Path) -> None:
    # Resolve before recursive deletion; only our staging directories can be removed.
    absolute = path.resolve()
    allowed = (root.resolve() / ".staging", root.resolve() / "index" / "snapshots")
    if not any(absolute.is_relative_to(base) and absolute != base for base in allowed):
        raise ValueError("Refusing to remove a path outside cube staging")
    if path.exists():
        shutil.rmtree(absolute)


def _chunk_paths(name: str, spec: dict, window=None, bands=None):
    ranges = [range(math.ceil(size / chunk)) for size, chunk in zip(spec["shape"], spec["chunks"])]
    if spec["spatial"] and window is not None:
        col, row, width, height = window
        ranges[-2] = range(row // spec["chunks"][-2], (row + height - 1) // spec["chunks"][-2] + 1)
        ranges[-1] = range(col // spec["chunks"][-1], (col + width - 1) // spec["chunks"][-1] + 1)
        if len(ranges) == 4 and bands is not None and name in {"image", "band_valid"}:
            ranges[1] = sorted({(band - 1) // spec["chunks"][1] for band in bands})
    for coordinates in product(*ranges):
        yield name + "/c" + ("/" + "/".join(map(str, coordinates)) if coordinates else "")


def _verify_chunks(store_path: Path, metadata: dict, variables, window, bands=None) -> int:
    checked = 0
    for name in variables:
        for relative in _chunk_paths(name, metadata["arrays"][name], window, bands):
            path = _inside(Path(store_path), relative)
            if not path.is_file() or file_sha256(path) != metadata["files"].get(relative):
                raise ValueError(f"Missing/corrupt cube chunk: {relative}")
            checked += 1
    return checked


def _open_at(path: Path, record: dict, *, all_chunks: bool = False):
    import numpy as np
    import zarr
    from .scene_reader import _utc
    from .scene_cube_plan import cube_product_id, slice_identity
    from .scene_products import grid_identity
    if file_sha256(path / "metadata.json") != record["metadata_sha256"]:
        raise ValueError("Cube segment manifest checksum mismatch")
    metadata = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
    if any(metadata.get(key) != value for key, value in SEGMENT_FORMAT.items()):
        raise ValueError("Unsupported cube segment")
    for field in (*RECORD_STRINGS, "acquired_utc"):
        if field == "metadata_sha256":
            continue
        expected, actual = record[field], metadata["record"][field]
        if field == "acquired_utc":
            expected = expected if isinstance(expected, datetime) else _utc(expected)
            actual = _utc(actual)
        if expected != actual:
            raise ValueError(f"Cube record identity mismatch: {field}")
    if metadata["record"]["store_path"] != _relative(metadata["record"]):
        raise ValueError("Cube record path mismatch")
    source, grid, processing = metadata["source"], metadata["grid"], metadata["processing"]
    if (record["slice_id"] != slice_identity(source, grid, processing)
            or record["cube_product_id"] != cube_product_id(source, grid, processing)
            or record["source_image_sha256"] != source["assets"]["image"]["source_sha256"]
            or record["target_grid_id"] != grid_identity(grid["crs"], grid["transform"], grid["width"], grid["height"])):
        raise ValueError("Cube manifest source/grid/processing identity mismatch")
    group = zarr.open_group(str(path), mode="r", use_consolidated=False)
    expected_files = {"zarr.json"}
    for name, spec in metadata["arrays"].items():
        expected_files.add(name + "/zarr.json")
        expected_files.update(_chunk_paths(name, spec))
        array = group[name]
        if (array.shape != tuple(spec["shape"]) or array.chunks != tuple(spec["chunks"])
                or array.dtype != np.dtype(spec["dtype"])
                or tuple(array.metadata.dimension_names or ()) != tuple(spec["dimension_names"])):
            raise ValueError(f"Cube array schema mismatch: {name}")
    actual_arrays = {p.parent.name for p in path.glob("*/zarr.json")}
    if actual_arrays != set(metadata["arrays"]) or expected_files != set(metadata["files"]):
        missing = sorted(expected_files - set(metadata["files"]))[:4]
        extra = sorted(set(metadata["files"]) - expected_files)[:4]
        raise ValueError(f"Cube file manifest does not cover every array and chunk: missing={missing}, extra={extra}")
    for relative in expected_files:
        variable = relative.split("/")[0]
        if all_chunks or relative.endswith("zarr.json") or not metadata["arrays"].get(variable, {}).get("spatial"):
            if file_sha256(_inside(path, relative)) != metadata["files"][relative]:
                raise ValueError(f"Cube file checksum mismatch: {relative}")
    if all_chunks:
        for block in metadata["window_hashes"]:
            col, row, width, height = block["window"]
            for name, expected in block["sha256"].items():
                array = group[name]
                selection = (0, slice(None), slice(row, row + height), slice(col, col + width)) if array.ndim == 4 else (
                    0, slice(row, row + height), slice(col, col + width))
                if hashlib.sha256(np.ascontiguousarray(array[selection]).tobytes()).hexdigest() != expected:
                    raise ValueError(f"Cube decoded values differ: {name}@{col},{row}")
    return metadata, group


def _open_segment(root: Path, record: dict, *, all_chunks: bool = False):
    return _open_at(_inside(Path(root), record["store_path"]), record, all_chunks=all_chunks)


def _write_segment(path: Path, *, source_root: Path, source: dict, grid: dict,
                   processing: dict, record: dict, origin: dict, check_space) -> dict:
    import numpy as np
    import zarr
    from zarr.codecs import BloscCodec
    from .scene_reader import _utc, iter_scene_grid_windows
    from rasterio.crs import CRS
    check_space(65536 + (grid["width"] + grid["height"]) * 16)
    path.mkdir(parents=True)
    group = zarr.open_group(str(path), mode="w", zarr_format=3)
    group.attrs.update({**SEGMENT_FORMAT, "slice_id": record["slice_id"],
                        "target_grid_id": record["target_grid_id"], "crs_wkt": grid["crs"],
                        "transform": grid["transform"], "unit_mode": "dn",
                        "quality_policy": "separate masks; unknown quality is not clear",
                        "band_names": [b.get("band_name", b.get("description")) for b in source["header"]["bands"]]})
    count, height, width = source["header"]["count"], grid["height"], grid["width"]
    chunk = processing["chunk_size"]
    arrays, handles = {}, {}

    def create(name, shape, chunks, dtype, dims, spatial=False, data=None, attrs=None):
        options = dict(chunks=chunks, dimension_names=dims, config={"write_empty_chunks": True},
                       attributes=attrs or {}, compressors=[BloscCodec(cname="zstd", clevel=3)])
        array = group.create_array(name, shape=shape, dtype=dtype, **options)
        if data is not None:
            array[...] = data
        arrays[name] = {"shape": list(shape), "chunks": list(chunks), "dtype": str(array.dtype),
                        "dimension_names": list(dims), "spatial": spatial}
        handles[name] = array
        return array

    dims = ("observation", "band", "y", "x")
    image = create("image", (1, count, height, width), (1, 1, chunk, chunk),
                   source["header"]["bands"][0]["dtype"], dims, True,
                   attrs={"grid_mapping": "spatial_ref", "coordinates": "acquired_utc", "units": "DN"})
    validity = create("band_valid", image.shape, image.chunks, "bool", dims, True)
    quality = create("udm", (1, 8, height, width), (1, 1, chunk, chunk), "uint8",
                     ("observation", "udm_band", "y", "x"), True)
    known = create("quality_known", (1, height, width), (1, chunk, chunk), "bool", ("observation", "y", "x"), True)
    clear = create("clear", known.shape, known.chunks, "bool", ("observation", "y", "x"), True)
    create("observation", (1,), (1,), "int64", ("observation",), data=np.array([0]))
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    elapsed = _utc(source["acquired_utc"]) - epoch
    microseconds = (elapsed.days * 86400 + elapsed.seconds) * 1000000 + elapsed.microseconds
    create("acquired_utc", (1,), (1,), "int64", ("observation",), data=np.array([microseconds]),
           attrs={"units": "microseconds since 1970-01-01 00:00:00", "calendar": "proleptic_gregorian", "timezone": "UTC"})
    create("band", (count,), (count,), "int16", ("band",), data=np.arange(1, count + 1))
    create("udm_band", (8,), (8,), "int16", ("udm_band",), data=np.arange(1, 9))
    a, b, c, d, e, f = grid["transform"]
    geographic = CRS.from_user_input(grid["crs"]).is_geographic
    create("x", (width,), (width,), "float64", ("x",), data=c + (np.arange(width) + .5) * a,
           attrs={"standard_name": "longitude" if geographic else "projection_x_coordinate"})
    create("y", (height,), (height,), "float64", ("y",), data=f + (np.arange(height) + .5) * e,
           attrs={"standard_name": "latitude" if geographic else "projection_y_coordinate"})
    create("spatial_ref", (), (), "int8", (), data=np.array(0),
           attrs={"crs_wkt": grid["crs"], "spatial_ref": grid["crs"],
                  "GeoTransform": " ".join(map(str, (c, a, b, f, d, e)))})
    paths = {role: _inside(source_root, asset["relative_path"]) for role, asset in source["assets"].items()}
    hashes = []
    for block in iter_scene_grid_windows(paths["image"], grid, list(range(1, count + 1)),
                                         quality_path=paths.get("quality"), udm_version=source.get("udm_version"),
                                         chunk_size=chunk):
        col, row, w, h = block["window"]
        selection = (0, slice(None), slice(row, row + h), slice(col, col + w))
        planes = (0, slice(row, row + h), slice(col, col + w))
        values = {"image": block["values"], "band_valid": block["band_valid"],
                  "udm": block["udm"] if block["udm"] is not None else np.zeros((8, h, w), dtype="uint8"),
                  "quality_known": block["quality_known"], "clear": block["clear"]}
        check_space(sum(value.nbytes for value in values.values()) * 2 + (count * 2 + 10) * 2048)
        for name, value in values.items():
            # write_empty_chunks is a runtime setting, lost when group[name] reopens an array.
            handles[name][selection if value.ndim == 3 else planes] = value
        hashes.append({"window": list(block["window"]), "sha256": {
            name: hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest() for name, value in values.items()}})
    files = {p.relative_to(path).as_posix(): file_sha256(p) for p in path.rglob("*") if p.is_file()}
    metadata = {**SEGMENT_FORMAT, "record": record, "source": source, "grid": grid, "processing": processing,
                "origin": origin,
                "arrays": arrays, "files": files, "window_hashes": hashes}
    check_space(len(json.dumps(metadata, indent=2).encode("utf-8")) * 2 + 4096)
    _atomic_json(path / "metadata.json", metadata)
    check_space()
    record = {**record, "metadata_sha256": file_sha256(path / "metadata.json")}
    _open_at(path, record, all_chunks=True)
    return record


def ingest_plan(plan: dict, *, source_root: Path, root: Path, max_slices: int | None = None) -> dict:
    """Execute only local, frozen sources. Re-running recovers or verifies each slice."""
    from .scene_cube_plan import (validate_cube_plan, software_versions, read_source_header,
                                  _source_plan_memberships, _project_geometry,
                                  _source_footprint, _slice_memberships, _json_safe)
    from .scene_index import read_snapshot
    from .scene_reader import _utc
    validate_cube_plan(plan)
    if plan["processing"]["software"] != software_versions():
        raise ValueError("Processing software differs from the frozen plan; create a new plan")
    source_root, root = Path(source_root), Path(root)
    if source_root.resolve() == root.resolve():
        raise ValueError("Source and derived archive roots must differ")
    _, manifest, snapshot_rows = read_snapshot(source_root, plan["source_snapshot"],
                                   expected_manifest_sha256=plan["source_snapshot_sha256"])
    if manifest["archive_id"] != plan["source_archive_id"]:
        raise ValueError("Source archive identity changed")
    members, polygons = _source_plan_memberships(source_root, plan["source_plan_id"], manifest, snapshot_rows)
    selected = {(row["scene_key"], row["profile"], row["observation_processing_id"]) for row in members}
    frozen_assets = {asset["asset_id"]: asset for asset in snapshot_rows["assets"]}
    frozen_observations = {row["observation_id"]: row for row in snapshot_rows["observations"]}
    frozen_metadata = {(row["scene_key"], row["metadata_sha256"]): row for row in snapshot_rows["scenes"]}
    for source in plan["sources"].values():
        observed = frozen_observations.get(source["observation_id"])
        if (not observed or observed["scene_key"] != source["scene_key"] or observed["profile"] != source["profile"]
                or _utc(observed["acquired_utc"]) != _utc(source["acquired_utc"])
                or observed["observation_processing_id"] != source["observation_processing_id"]
                or observed["integrity_status"] != "verified" or not observed["is_active"]):
            raise ValueError("Source observation differs from the pinned snapshot")
        if (source["scene_key"], source["profile"], source["observation_processing_id"]) not in selected:
            raise ValueError("Source observation is not selected by the frozen source plan")
        instrument = frozen_metadata.get((source["scene_key"], source["assets"]["metadata"]["source_sha256"]), {}).get("instrument")
        if instrument != source.get("instrument"):
            raise ValueError("Source instrument differs from the pinned metadata version")
        for role, asset in source["assets"].items():
            frozen = frozen_assets.get(asset["asset_id"])
            if (not frozen or observed.get(f"{role}_asset_id") != asset["asset_id"]
                    or _json_safe(frozen) != asset):
                raise ValueError("Source asset differs from the pinned snapshot")
    from shapely.geometry import shape
    projected = {plot_id: _project_geometry(shape(polygons[plot_id]["geometry"]).segmentize(0.01),
                                            "EPSG:4326", plan["grid_spec"]["crs"])
                 for plot_id in {member["plot_id"] for member in members}}
    expected_memberships = []
    for source in plan["sources"].values():
        source_members = [member for member in members if
                          (member["scene_key"], member["profile"], member["observation_processing_id"]) ==
                          (source["scene_key"], source["profile"], source["observation_processing_id"])]
        footprint = _source_footprint(source["header"], plan["grid_spec"]["crs"])
        intersections = {member["plot_id"]: projected[member["plot_id"]].intersection(footprint)
                         for member in source_members}
        for item in plan["slices"]:
            if item["source_observation_id"] == source["observation_id"]:
                expected = _slice_memberships(source_members, intersections, plan["grids"][item["target_grid_id"]],
                                              item["slice_id"], plan["source_plan_id"])
                if not expected:
                    raise ValueError("Cube slice has no selected source membership on its target grid")
                expected_memberships.extend(expected)
    if sorted(map(digest, expected_memberships)) != sorted(map(digest, plan["memberships"])):
        raise ValueError("Cube memberships differ from the frozen source plan and slice bindings")
    slices = plan["slices"]
    if max_slices is not None:
        if isinstance(max_slices, bool) or not isinstance(max_slices, int) or max_slices < 1:
            raise ValueError("max_slices must be a positive integer")
        slices = slices[:max_slices]
    result, verified_sources = [], set()
    with _store_lock(root / "locks" / "scene-cube.lock"):
        _check_root(root, create=True)
        frozen_plan_path = root / "plans" / plan["plan_id"] / "plan.json"
        if frozen_plan_path.exists():
            saved = json.loads(frozen_plan_path.read_text(encoding="utf-8"))
            validate_cube_plan(saved)
            if saved["plan_id"] != plan["plan_id"]:
                raise ValueError("Derived archive plan conflicts with the requested plan")
        else:
            _atomic_json(frozen_plan_path, plan)
        origin = {key: plan[key] for key in ("plan_id", "source_archive_id", "source_snapshot",
                                             "source_snapshot_sha256", "source_plan_id")}
        with closing(_connect(root)) as db:
            existing = {row[0]: json.loads(row[1]) for row in db.execute("SELECT slice_id,record_json FROM slices")}
            used_bytes = sum(p.stat().st_size for row in plan["slices"] for p in
                             _inside(root, _relative(row)).rglob("*") if p.is_file())
            for entry in slices:
                source = plan["sources"][entry["source_observation_id"]]
                grid = plan["grids"][entry["target_grid_id"]]
                record = {**entry, "scene_key": source["scene_key"], "profile": source["profile"],
                          "acquired_utc": source["acquired_utc"], "source_archive_id": plan["source_archive_id"],
                          "source_image_sha256": source["assets"]["image"]["source_sha256"],
                          "grid_family_id": grid["grid_family_id"], "tile_id": grid["tile_id"]}
                record["store_path"] = _relative(record)
                final = _inside(root, record["store_path"])
                if entry["slice_id"] in existing:
                    stored = existing[entry["slice_id"]]
                    if any(stored.get(key) != value for key, value in record.items()):
                        raise ValueError("Existing slice conflicts with frozen identity")
                    _open_segment(root, stored, all_chunks=True)
                    record, status = stored, "reused"
                elif final.exists():
                    record["metadata_sha256"] = file_sha256(final / "metadata.json")
                    recovered, _ = _open_segment(root, record, all_chunks=True)
                    if (recovered["source"] != source or recovered["grid"] != grid
                            or recovered["processing"] != plan["processing"]):
                        raise ValueError("Uncommitted cube segment differs from the frozen plan")
                    status = "recovered"
                else:
                    def verify_sources():
                        for asset in source["assets"].values():
                            if file_sha256(_inside(source_root, asset["relative_path"])) != asset["source_sha256"]:
                                raise ValueError(f"Source asset changed: {asset['asset_id']}")
                        names = [band["band_name"] for band in source["header"]["bands"]]
                        if read_source_header(_inside(source_root, source["assets"]["image"]["relative_path"]), names) != source["header"]:
                            raise ValueError("Actual image header differs from the frozen source header")
                        if "quality" in source["assets"] and read_source_header(
                                _inside(source_root, source["assets"]["quality"]["relative_path"])) != source["quality_header"]:
                            raise ValueError("Actual quality header differs from the frozen source header")
                    if source["observation_id"] not in verified_sources:
                        verify_sources()
                        verified_sources.add(source["observation_id"])
                    staging = root / ".staging" / (entry["slice_id"] + ".zarr")
                    _remove_staging(root, staging)
                    def check_space(additional_bytes=0):
                        if shutil.disk_usage(root).free < plan["budget"]["min_free_gib"] * (1 << 30) + additional_bytes:
                            raise OSError("Insufficient free disk for cube plan")
                        # ponytail: scan one staged tile; keep a byte counter if tiny chunks make this costly.
                        staged_bytes = sum(p.stat().st_size for p in staging.rglob("*") if p.is_file())
                        if used_bytes + staged_bytes + additional_bytes > plan["budget"]["max_output_bytes"]:
                            raise OSError("Cube output exceeds frozen byte budget")
                    try:
                        check_space()
                        record = _write_segment(staging, source_root=source_root, source=source, grid=grid,
                                                processing=plan["processing"], record=record, origin=origin,
                                                check_space=check_space)
                        verify_sources()
                        check_space()
                        segment_bytes = sum(p.stat().st_size for p in staging.rglob("*") if p.is_file())
                        final.parent.mkdir(parents=True, exist_ok=True)
                        os.rename(staging, final)
                        used_bytes += segment_bytes
                    finally:
                        _remove_staging(root, staging)
                    status = "committed"
                with db:
                    db.execute("INSERT OR IGNORE INTO slices VALUES (?,?)", (entry["slice_id"], json.dumps(record)))
                    for member in plan["memberships"]:
                        if member["slice_id"] == entry["slice_id"]:
                            member = {**member, **{key: value for key, value in origin.items() if key != "plan_id"},
                                      "cube_plan_id": plan["plan_id"]}
                            db.execute("INSERT OR IGNORE INTO memberships VALUES (?,?,?)",
                                       (entry["slice_id"], digest(member), json.dumps(member)))
                existing[entry["slice_id"]] = record
                result.append({"slice_id": entry["slice_id"], "status": status})
    snapshot = publish_index(root)
    return {"plan_id": plan["plan_id"], "snapshot": snapshot.name, "slices": result, "orders_submitted": 0}


def verify_archive(root: Path) -> dict:
    from .scene_cube_reader import CubeReader
    committed, rows = records(root), []
    try:
        reader = CubeReader(root)
        indexed = reader._dataset.to_table(columns=["slice_id", "metadata_sha256"]).to_pylist()
        if (len(indexed) != len(committed) or
                {(row["slice_id"], row["metadata_sha256"]) for row in indexed} !=
                {(row["slice_id"], row["metadata_sha256"]) for row in committed}):
            raise ValueError("Current cube index differs from the committed ledger; republish scene-cube-index")
        index = {"status": "verified", "snapshot": reader.generation, "rows": len(indexed)}
    except Exception as exc:
        index = {"status": "corrupt_or_stale", "error": f"{type(exc).__name__}: {exc}"}
    for record in committed:
        try:
            metadata, _ = _open_segment(root, record, all_chunks=True)
            rows.append({"slice_id": record["slice_id"], "status": "verified", "files_checked": len(metadata["files"])})
        except Exception as exc:
            rows.append({"slice_id": record["slice_id"], "status": "corrupt", "error": f"{type(exc).__name__}: {exc}"})
    return {"accepted": bool(rows) and index["status"] == "verified" and
                        all(row["status"] == "verified" for row in rows), "index": index, "slices": rows}
