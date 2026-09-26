"""Parquet publication for the PSScene SQLite operations ledger."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path, PureWindowsPath

from .cube import _store_lock
from .scene_archive import validate_asset_type
from .scene_products import profile_config


TABLES = ("scenes", "assets", "observations", "bands", "memberships", "windows", "quality")


def _arrow():
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("Scenes indexes require the 'scenes' optional dependencies") from exc
    return pa, pq


def _write_parquet(path: Path, rows: list[dict], schema) -> None:
    pa, pq = _arrow()
    table = pa.Table.from_pylist(rows, schema=schema)
    pq.write_table(table, path, compression="zstd")


def _schemas():
    pa, _ = _arrow()
    return {
        "scenes": pa.schema([
            ("scene_key", pa.string()), ("metadata_sha256", pa.string()),
            ("metadata_relpath", pa.string()), ("acquired_utc", pa.string()),
            ("published_utc", pa.string()), ("updated_utc", pa.string()),
            ("instrument", pa.string()), ("satellite_id", pa.string()), ("strip_id", pa.string()),
            ("scene_cloud_fraction", pa.float64()), ("is_active_metadata", pa.bool_()),
        ]),
        "assets": pa.schema([
            ("asset_id", pa.string()), ("scene_key", pa.string()), ("role", pa.string()),
            ("asset_type", pa.string()), ("processing_id", pa.string()), ("source_sha256", pa.string()),
            ("relative_path", pa.string()), ("original_filename", pa.string()), ("media_type", pa.string()),
            ("size_bytes", pa.int64()), ("status", pa.string()), ("integrity_status", pa.string()),
            ("verified_utc", pa.string()), ("grid_id", pa.string()), ("crs_epsg", pa.int32()),
            ("crs_wkt", pa.string()), ("transform_encoding", pa.string()),
            ("transform", pa.list_(pa.float64())), ("width", pa.int32()), ("height", pa.int32()),
            ("band_count", pa.int32()), ("header_relpath", pa.string()),
            ("referenced_by_active_observation", pa.bool_()),
        ]),
        "observations": pa.schema([
            ("observation_id", pa.string()), ("scene_key", pa.string()), ("profile", pa.string()),
            ("observation_processing_id", pa.string()), ("image_asset_id", pa.string()),
            ("quality_asset_id", pa.string()), ("xml_asset_id", pa.string()),
            ("metadata_asset_id", pa.string()), ("acquired_utc", pa.string()),
            ("is_active", pa.bool_()), ("integrity_status", pa.string()), ("committed_utc", pa.string()),
        ]),
        "bands": pa.schema([
            ("asset_id", pa.string()), ("band_index", pa.int32()), ("band_name", pa.string()),
            ("dtype", pa.string()), ("nodata", pa.float64()), ("colorinterp", pa.string()),
        ]),
        "memberships": pa.schema([
            ("plan_id", pa.string()), ("candidate_snapshot_id", pa.string()),
            ("input_id", pa.string()), ("plot_id", pa.string()), ("aoi_id", pa.string()),
            ("geometry_version", pa.string()), ("window_id", pa.string()), ("event_id", pa.string()),
            ("scene_key", pa.string()), ("profile", pa.string()),
            ("observation_processing_id", pa.string()), ("selected", pa.bool_()),
            ("selection_reason", pa.string()),
        ]),
        "windows": pa.schema([
            ("plan_id", pa.string()), ("candidate_snapshot_id", pa.string()),
            ("input_id", pa.string()), ("window_id", pa.string()), ("plot_id", pa.string()),
            ("geometry_version", pa.string()), ("profile", pa.string()), ("event_id", pa.string()),
            ("start_utc", pa.string()), ("end_exclusive_utc", pa.string()),
            ("catalog_scene_count", pa.int32()), ("eligible_scene_count", pa.int32()),
            ("selected_scene_count", pa.int32()), ("required_asset_count", pa.int32()),
            ("verified_asset_count", pa.int32()), ("required_observation_count", pa.int32()),
            ("committed_observation_count", pa.int32()), ("status", pa.string()), ("reason", pa.string()),
        ]),
        "quality": pa.schema([
            ("qa_id", pa.string()), ("input_id", pa.string()), ("plot_id", pa.string()),
            ("geometry_version", pa.string()), ("image_asset_id", pa.string()),
            ("quality_asset_id", pa.string()), ("image_committed", pa.bool_()),
            ("image_integrity_status", pa.string()), ("udm2_present", pa.bool_()),
            ("udm_version", pa.string()), ("qa_config_hash", pa.string()),
            ("requested_pixels", pa.int64()),
            ("observed_pixels", pa.int64()), ("classified_pixels", pa.int64()),
            ("valid_coverage_fraction", pa.float64()), ("quality_coverage_fraction", pa.float64()),
            ("clear_fraction", pa.float64()), ("cloud_fraction", pa.float64()),
            ("shadow_fraction", pa.float64()), ("haze_fraction", pa.float64()),
            ("snow_fraction", pa.float64()), ("unusable_fraction", pa.float64()),
            ("quality_reason", pa.string()), ("computed_utc", pa.string()),
        ]),
    }


def write_plan_tables(plan_dir: Path, plan: dict) -> None:
    """Publish the immutable plan-local membership and requested-role tables."""
    if (plan_dir / "memberships.parquet").exists() and (plan_dir / "requested_assets.parquet").exists():
        return
    pa, _ = _arrow()
    membership_schema = _schemas()["memberships"]
    memberships = [{"plan_id": plan["plan_id"], "candidate_snapshot_id": plan["candidate_snapshot_id"],
                    **row} for row in plan["memberships"]]
    _write_parquet(plan_dir / "memberships.parquet", memberships, membership_schema)
    config = profile_config(plan["profile"])
    asset_types = {"image": config["image_asset_type"], "quality": config["quality_asset_type"],
                   "xml": config["xml_asset_type"], "metadata": None}
    requested = [{"plan_id": plan["plan_id"], "scene_key": f"PSScene:{scene_id}",
                  "profile": plan["profile"], "role": role, "asset_type": asset_types[role]}
                 for scene_id in plan["selected_scene_ids"] for role in plan["required_roles"]]
    schema = pa.schema([("plan_id", pa.string()), ("scene_key", pa.string()),
                        ("profile", pa.string()), ("role", pa.string()), ("asset_type", pa.string())])
    _write_parquet(plan_dir / "requested_assets.parquet", requested, schema)


def _rows(db, table: str) -> list[dict]:
    return [dict(row) for row in db.execute(f"SELECT * FROM {table}")]


def _asset_snapshot_row(row: dict, referenced_ids: set[str]) -> dict:
    value = dict(row)
    encoded = value.pop("transform_json", None)
    value["transform"] = json.loads(encoded) if encoded else None
    value["referenced_by_active_observation"] = value["asset_id"] in referenced_ids
    return value


def _window_rows(db) -> list[dict]:
    windows = _rows(db, "windows")
    assets = _rows(db, "assets")
    observations = _rows(db, "observations")
    verified = {(row["scene_key"], row["processing_id"], row["role"])
                for row in assets if row["integrity_status"] == "verified"}
    committed = {(row["scene_key"], row["profile"], row["observation_processing_id"])
                 for row in observations
                 if row["integrity_status"] == "verified"}
    output = []
    for window in windows:
        members = [dict(row) for row in db.execute(
            """SELECT * FROM memberships WHERE plan_id=? AND input_id=? AND window_id=?
               AND plot_id=? AND geometry_version=? AND profile=?""", (
                window["plan_id"], window["input_id"], window["window_id"], window["plot_id"],
                window["geometry_version"], window["profile"]))]
        all_scenes = {row["scene_key"] for row in members}
        selected = {(row["scene_key"], row["observation_processing_id"])
                    for row in members if row["selected"]}
        required_roles = set(profile_config(window["profile"])["required_roles"])
        verified_count = sum((scene, processing, role) in verified
                             for scene, processing in selected for role in required_roles)
        committed_count = sum((scene, window["profile"], processing) in committed
                              for scene, processing in selected)
        required_assets = len(selected) * len(required_roles)
        if not all_scenes:
            status, reason = "no_catalog_match", "no_catalog_match"
        elif not selected:
            status, reason = "not_selected", "no_candidates_selected"
        elif verified_count == required_assets and committed_count == len(selected):
            status, reason = "complete", None
        elif verified_count or committed_count:
            status, reason = "partial", "selected_requirements_incomplete"
        else:
            status, reason = "pending", window.get("reason")
        output.append({**window, "catalog_scene_count": len(all_scenes),
                       "eligible_scene_count": len(all_scenes), "selected_scene_count": len(selected),
                       "required_asset_count": required_assets, "verified_asset_count": verified_count,
                       "required_observation_count": len(selected),
                       "committed_observation_count": committed_count, "status": status, "reason": reason})
    return output


def publish_snapshot(archive) -> Path:
    """Publish one archive-wide, internally consistent Parquet generation."""
    # ponytail: one publisher per archive; split locks only if publication is a bottleneck.
    with _store_lock(archive.root / "index" / ".publisher.lock"):
        return _publish_snapshot(archive)


def _publish_snapshot(archive) -> Path:
    schemas = _schemas()
    index = archive.root / "index"
    index.mkdir(parents=True, exist_ok=True)
    generation = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "_" + uuid.uuid4().hex[:8]
    staging = index / "snapshots" / (generation + ".writing")
    target = index / "snapshots" / generation
    try:
        staging.mkdir(parents=True)
        with archive.connect() as db:
            # A connection context alone does not start a transaction for SELECTs.
            db.execute("BEGIN")
            plan_ids = [row[0] for row in db.execute("SELECT plan_id FROM plans ORDER BY plan_id")]
            active_ids = {row[0] for row in db.execute("SELECT observation_id FROM active_observations")}
            referenced_ids = {value for row in _rows(db, "observations") for value in
                              (row["image_asset_id"], row["quality_asset_id"], row["xml_asset_id"],
                               row["metadata_asset_id"]) if value and row["observation_id"] in active_ids}
            table_rows = {
                "scenes": [{**row, "is_active_metadata": bool(row["is_active_metadata"])}
                           for row in _rows(db, "scenes")],
                "assets": [_asset_snapshot_row(row, referenced_ids) for row in _rows(db, "assets")],
                "observations": [{**row, "is_active": row["observation_id"] in active_ids}
                                 for row in _rows(db, "observations")],
                "bands": _rows(db, "bands"),
                "memberships": [{**row, "selected": bool(row["selected"])} for row in _rows(db, "memberships")],
                "windows": _window_rows(db),
                "quality": [{**row, "image_committed": bool(row["image_committed"]),
                              "udm2_present": bool(row["udm2_present"])}
                             for row in _rows(db, "quality")],
            }
        _validate_relations(archive.root, table_rows, plan_ids)
        hashes, counts = {}, {}
        for name in TABLES:
            path = staging / f"{name}.parquet"
            _write_parquet(path, table_rows[name], schemas[name])
            hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
            counts[name] = len(table_rows[name])
        snapshot = {"schema_version": 1, "scope": "archive", "archive_id": archive.archive["archive_id"],
                    "generation": generation, "plan_ids": plan_ids, "table_rows": counts,
                    "table_sha256": hashes, "published_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        encoded = (json.dumps(snapshot, indent=2, sort_keys=True) + "\n").encode("utf-8")
        manifest_sha256 = hashlib.sha256(encoded).hexdigest()
        (staging / "snapshot.json").write_bytes(encoded)
        (staging / "snapshot.sha256").write_text(manifest_sha256 + "\n", encoding="ascii")
        os.replace(staging, target)
        current = index / "CURRENT.json"
        temp = current.with_name("CURRENT.json.part")
        temp.write_text(json.dumps({"generation": generation, "snapshot_sha256": manifest_sha256},
                                   indent=2) + "\n", encoding="utf-8")
        os.replace(temp, current)
        return target
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _archive_path(root: Path, relative: str) -> Path:
    """Reject traversal, absolute paths and links escaping a relocated archive."""
    if (not isinstance(relative, str) or not relative or Path(relative).is_absolute()
            or PureWindowsPath(relative).drive or ".." in PureWindowsPath(relative).parts):
        raise ValueError(f"Invalid Scenes archive-relative path: {relative!r}")
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Scenes path escapes archive: {relative!r}")
    return path


def _validate_relations(root: Path, rows: dict[str, list[dict]], plan_ids: list[str]) -> None:
    """Check committed references without requiring pending scenes to be downloaded."""
    def unique(table, columns):
        keys = [tuple(row[column] for column in columns) for row in rows[table]]
        if any(any(value is None for value in key) for key in keys) or len(set(keys)) != len(keys):
            raise ValueError(f"Duplicate or null {table} snapshot keys")

    for table, columns in {
        "scenes": ("scene_key", "metadata_sha256"), "assets": ("asset_id",),
        "observations": ("observation_id",), "bands": ("asset_id", "band_index"),
        "memberships": ("plan_id", "input_id", "plot_id", "geometry_version", "window_id",
                        "scene_key", "profile", "observation_processing_id"),
        "windows": ("plan_id", "input_id", "plot_id", "geometry_version", "window_id", "profile"),
        "quality": ("qa_id",),
    }.items():
        unique(table, columns)
    assets = {row["asset_id"]: row for row in rows["assets"]}
    band_indexes = {}
    for band in rows["bands"]:
        if band["asset_id"] not in assets:
            raise ValueError("Snapshot band references missing asset")
        band_indexes.setdefault(band["asset_id"], set()).add(band["band_index"])
    for asset in assets.values():
        _archive_path(root, asset["relative_path"])
        if asset["header_relpath"]:
            _archive_path(root, asset["header_relpath"])
        count = asset["band_count"] or 0
        if count < 0 or band_indexes.get(asset["asset_id"], set()) != set(range(1, count + 1)):
            raise ValueError("Snapshot asset/band count mismatch")
    active_metadata = set()
    for scene in rows["scenes"]:
        _archive_path(root, scene["metadata_relpath"])
        if scene["is_active_metadata"]:
            if scene["scene_key"] in active_metadata:
                raise ValueError("Multiple active metadata versions in snapshot")
            active_metadata.add(scene["scene_key"])
    active, referenced = set(), set()
    for observation in rows["observations"]:
        required = profile_config(observation["profile"])["required_roles"]
        key = (observation["scene_key"], observation["profile"], observation["observation_processing_id"])
        if observation["is_active"]:
            if key in active:
                raise ValueError("Multiple active observation versions in snapshot")
            active.add(key)
        for role in ("image", "quality", "xml", "metadata"):
            asset_id = observation[f"{role}_asset_id"]
            if not asset_id and role not in required:
                continue
            asset = assets.get(asset_id)
            if (not asset or asset["role"] != role or asset["scene_key"] != observation["scene_key"]
                    or asset["processing_id"] != observation["observation_processing_id"]
                    or asset["integrity_status"] != "verified"):
                raise ValueError("Snapshot observation references missing or mismatched asset")
            validate_asset_type(observation["profile"], role, asset["asset_type"])
            if observation["is_active"]:
                referenced.add(asset_id)
    if any(asset["referenced_by_active_observation"] != (asset_id in referenced)
           for asset_id, asset in assets.items()):
        raise ValueError("Snapshot active asset flags do not match observations")
    for quality in rows["quality"]:
        image = assets.get(quality["image_asset_id"])
        udm = assets.get(quality["quality_asset_id"])
        if (not image or image["role"] != "image" or (quality["quality_asset_id"] and
                (not udm or udm["role"] != "quality" or udm["scene_key"] != image["scene_key"]))):
            raise ValueError("Snapshot quality references missing or mismatched asset")
    window_columns = ("plan_id", "input_id", "plot_id", "geometry_version", "window_id", "profile")
    windows = {tuple(row[key] for key in window_columns): row for row in rows["windows"]}
    members = {key: [] for key in windows}
    for member in rows["memberships"]:
        key = tuple(member[column] for column in window_columns)
        if key not in windows or member["plan_id"] not in plan_ids:
            raise ValueError("Snapshot membership references missing window or plan")
        members[key].append(member)
    verified = {(row["scene_key"], row["processing_id"], row["role"])
                for row in assets.values() if row["integrity_status"] == "verified"}
    committed = {(row["scene_key"], row["profile"], row["observation_processing_id"])
                 for row in rows["observations"] if row["integrity_status"] == "verified"}
    for key, window in windows.items():
        if window["plan_id"] not in plan_ids:
            raise ValueError("Snapshot window references missing plan")
        selected = {(row["scene_key"], row["observation_processing_id"])
                    for row in members[key] if row["selected"]}
        required_roles = profile_config(window["profile"])["required_roles"]
        counts = {
            "catalog_scene_count": len({row["scene_key"] for row in members[key]}),
            "selected_scene_count": len(selected), "required_observation_count": len(selected),
            "required_asset_count": len(selected) * len(required_roles),
            "verified_asset_count": sum((scene, processing, role) in verified
                                        for scene, processing in selected for role in required_roles),
            "committed_observation_count": sum((scene, window["profile"], processing) in committed
                                               for scene, processing in selected),
        }
        if any(window[name] != count for name, count in counts.items()):
            raise ValueError("Snapshot window counts do not match memberships and committed assets")
        if not counts["catalog_scene_count"]:
            status = "no_catalog_match"
        elif not selected:
            status = "not_selected"
        elif (counts["verified_asset_count"] == counts["required_asset_count"]
              and counts["committed_observation_count"] == counts["required_observation_count"]):
            status = "complete"
        elif counts["verified_asset_count"] or counts["committed_observation_count"]:
            status = "partial"
        else:
            status = "pending"
        if window["status"] != status:
            raise ValueError("Snapshot window status does not match committed assets")


def read_snapshot(root: Path, snapshot: str | None = None, *,
                  expected_manifest_sha256: str | None = None) -> tuple[Path, dict, dict[str, list[dict]]]:
    """Pin and validate one generation; callers can reuse its returned in-memory rows.

    Checks metadata/index integrity, not the raster asset bytes. No cross-call cache:
    read-only consumers may keep this explicit result, while later opens recheck disk.
    Legacy generation-only CURRENT pointers and manifests remain readable.
    """
    root = Path(root)
    if snapshot is None:
        current = json.loads((root / "index" / "CURRENT.json").read_text(encoding="utf-8"))
        snapshot = current["generation"]
        pointer_hash = current.get("snapshot_sha256")
        if expected_manifest_sha256 and pointer_hash and pointer_hash != expected_manifest_sha256:
            raise ValueError("Scenes CURRENT manifest hash differs from requested hash")
        expected_manifest_sha256 = expected_manifest_sha256 or pointer_hash
    if (not isinstance(snapshot, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", snapshot)
            or snapshot.endswith(".writing")):
        raise ValueError("Invalid or unpublished Scenes snapshot generation")
    path = _archive_path(root, f"index/snapshots/{snapshot}")
    encoded = _archive_path(root, f"index/snapshots/{snapshot}/snapshot.json").read_bytes()
    actual_hash = hashlib.sha256(encoded).hexdigest()
    sidecar = _archive_path(root, f"index/snapshots/{snapshot}/snapshot.sha256")
    recorded_hash = sidecar.read_text(encoding="ascii").strip() if sidecar.exists() else None
    if any(value and value != actual_hash for value in (expected_manifest_sha256, recorded_hash)):
        raise ValueError("Scenes snapshot manifest SHA256 mismatch")
    manifest = json.loads(encoded)
    archive = json.loads((root / "archive.json").read_text(encoding="utf-8"))
    if (manifest.get("schema_version") != 1 or manifest.get("scope") != "archive"
            or manifest.get("generation") != snapshot or manifest.get("archive_id") != archive["archive_id"]):
        raise ValueError("Scenes snapshot schema, generation or archive identity mismatch")
    counts, hashes = manifest.get("table_rows", {}), manifest.get("table_sha256", {})
    if (set(counts) != set(TABLES) or set(hashes) != {f"{name}.parquet" for name in TABLES}
            or any(type(count) is not int or count < 0 for count in counts.values())):
        raise ValueError("Scenes snapshot table manifest is incomplete or invalid")
    plan_ids = manifest.get("plan_ids")
    if (not isinstance(plan_ids, list) or any(not isinstance(plan_id, str) for plan_id in plan_ids)
            or len(set(plan_ids)) != len(plan_ids)):
        raise ValueError("Invalid Scenes snapshot plan IDs")
    pa, pq = _arrow()
    schemas, rows = _schemas(), {}
    for name in TABLES:
        file = _archive_path(root, f"index/snapshots/{snapshot}/{name}.parquet")
        contents = file.read_bytes()
        if hashlib.sha256(contents).hexdigest() != hashes[file.name]:
            raise ValueError(f"Scenes snapshot table SHA256 mismatch: {name}")
        # Parse the same bytes that were hashed, avoiding a second mutable file read.
        table = pq.read_table(pa.BufferReader(contents))
        if not table.schema.equals(schemas[name], check_metadata=False) or table.num_rows != counts[name]:
            raise ValueError(f"Scenes snapshot table schema or row count mismatch: {name}")
        rows[name] = table.to_pylist()
    _validate_relations(root, rows, plan_ids)
    return path, manifest, rows


def current_snapshot(root: Path, snapshot: str | None = None) -> Path:
    """Return a pinned generation only after validating its manifest and all tables."""
    return read_snapshot(root, snapshot)[0]
