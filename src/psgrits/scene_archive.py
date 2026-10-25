"""Immutable PSScene byte objects with a small SQLite operations ledger."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from http.client import IncompleteRead
from pathlib import Path

from .resource_guard import BudgetExceeded, TransferBudget, ensure_free_space
from .scene_products import TRANSFORM_ENCODING, affine6, canonical_json, digest, grid_identity, profile_config


SCHEMA_VERSION = 1
RECEIVE_BLOCK = 1 << 20


def validate_asset_type(profile: str, role: str, asset_type: str | None) -> None:
    config = profile_config(profile)
    expected = config.get(f"{role}_asset_type")
    if role not in config["required_roles"] or asset_type != expected:
        raise ValueError(f"{profile} {role} asset type mismatch: expected {expected!r}, found {asset_type!r}")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def file_sha256(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(RECEIVE_BLOCK):
            value.update(block)
    return value.hexdigest()


def _atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".part")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def build_plan(*, candidates: Path, windows: Path, aois: Path, root: Path,
               profile: str = "sr8", extent_mode: str = "full_scene",
               budget_bytes: int, max_asset_bytes: int, min_free_gib: int) -> tuple[dict, Path]:
    """Freeze a plan without contacting Planet or creating an order."""
    product = profile_config(profile)
    if extent_mode != "full_scene":
        raise ValueError("The first Scenes implementation supports only full_scene")
    if budget_bytes < 1 or max_asset_bytes < 1 or min_free_gib < 0:
        raise ValueError("Scene budget and asset limits must be positive")
    rows, window_rows = _read_csv(candidates), _read_csv(windows)
    if not rows:
        raise ValueError("Candidate snapshot is empty")
    required_candidate = {"candidate_id", "window_ids", "plot_id", "source_kind", "source_id", "selected"}
    if any(not required_candidate <= row.keys() for row in rows):
        raise ValueError("Candidate snapshot has missing columns")
    if any(row["source_kind"] != "scenes" for row in rows):
        raise ValueError("scene-plan accepts only scenes candidates")
    window_by_id = {row["window_id"]: row for row in window_rows}
    if len(window_by_id) != len(window_rows):
        raise ValueError("Window IDs must be unique")
    source_hashes = {name: file_sha256(path) for name, path in
                     (("candidates", candidates), ("windows", windows), ("aois", aois))}
    input_id = digest({"windows": source_hashes["windows"], "aois": source_hashes["aois"]})[:20]
    candidate_source = [{key: value for key, value in row.items()
                         if key not in {"selected", "selection_reason"}} for row in rows]
    candidate_snapshot_id = digest({"candidates": candidate_source})[:20]
    memberships = []
    selected_scenes = set()
    for row in rows:
        selected_text = row["selected"].strip().lower()
        if selected_text not in {"true", "false"}:
            raise ValueError(f"Invalid selected value for {row['candidate_id']}")
        selected = selected_text == "true"
        if selected:
            selected_scenes.add(row["source_id"])
        for window_id in filter(None, row["window_ids"].split(";")):
            window = window_by_id.get(window_id)
            if not window or window.get("plot_id") != row["plot_id"]:
                raise ValueError(f"Candidate/window mismatch: {row['candidate_id']} / {window_id}")
            memberships.append({
                "input_id": input_id, "plot_id": row["plot_id"], "aoi_id": row.get("aoi_id") or row["plot_id"],
                "geometry_version": source_hashes["aois"][:16], "window_id": window_id,
                "event_id": window.get("event_id") or "", "scene_key": f"PSScene:{row['source_id']}",
                "profile": profile, "observation_processing_id": digest({"extent_mode": extent_mode}),
                "selected": selected, "selection_reason": row.get("selection_reason") or
                ("selected_in_candidate_snapshot" if selected else "not_selected_in_candidate_snapshot"),
            })
    plan_body = {
        "schema_version": SCHEMA_VERSION,
        "input_id": input_id,
        "candidate_snapshot_id": candidate_snapshot_id,
        "source_hashes": source_hashes,
        "profile": profile,
        "item_type": product["item_type"],
        "product_bundle": product["product_bundle"],
        "extent_mode": extent_mode,
        "fallback_profile": None,
        "cloud_filter": None,
        "budget": {"hard_source_byte_upper_bound": int(budget_bytes),
                   "max_asset_bytes": int(max_asset_bytes), "min_free_gib": int(min_free_gib)},
        "selected_scene_ids": sorted(selected_scenes),
        "memberships": sorted(memberships, key=lambda row: (row["window_id"], row["scene_key"])),
        "required_roles": list(product["required_roles"]),
    }
    plan_id = digest(plan_body)[:20]
    plan = {**plan_body, "plan_id": plan_id, "created_utc": utc_now()}
    plan_dir = root / "plans" / plan_id
    if plan_dir.exists():
        existing = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
        if {key: existing.get(key) for key in plan_body} != plan_body:
            raise FileExistsError(f"Plan directory has different content: {plan_dir}")
        plan = existing
    else:
        plan_dir.mkdir(parents=True)
        _atomic_json(plan_dir / "plan.json", plan)
        shutil.copyfile(candidates, plan_dir / "candidates.csv")
        input_dir = root / "inputs" / input_id
        input_dir.mkdir(parents=True, exist_ok=True)
        for source, name in ((windows, "time_windows.csv"), (aois, "download_aois.geojson")):
            target = input_dir / name
            if not target.exists():
                shutil.copyfile(source, target)
        _atomic_json(input_dir / "input_manifest.json", {"input_id": input_id, "source_hashes": source_hashes})
    archive = SceneArchive(root)
    archive.register_plan(plan, window_rows)
    from .scene_index import write_plan_tables
    write_plan_tables(plan_dir, plan)
    return plan, plan_dir / "plan.json"


class SceneArchive:
    """Single-host state and immutable byte storage for PSScene deliveries."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "operations.sqlite"
        archive_path = self.root / "archive.json"
        if not archive_path.exists():
            _atomic_json(archive_path, {"schema_version": SCHEMA_VERSION,
                                       "archive_id": uuid.uuid4().hex, "created_utc": utc_now()})
        self.archive = json.loads(archive_path.read_text(encoding="utf-8"))
        self._init_database()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=30000")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _init_database(self) -> None:
        statements = [
            """CREATE TABLE IF NOT EXISTS plans (
                plan_id TEXT PRIMARY KEY, input_id TEXT NOT NULL, candidate_snapshot_id TEXT NOT NULL,
                profile TEXT NOT NULL, plan_json TEXT NOT NULL, created_utc TEXT NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS memberships (
                plan_id TEXT NOT NULL, input_id TEXT NOT NULL, plot_id TEXT NOT NULL,
                geometry_version TEXT NOT NULL, window_id TEXT NOT NULL, scene_key TEXT NOT NULL,
                profile TEXT NOT NULL, observation_processing_id TEXT NOT NULL,
                aoi_id TEXT, event_id TEXT, selected INTEGER NOT NULL, selection_reason TEXT NOT NULL,
                candidate_snapshot_id TEXT NOT NULL,
                PRIMARY KEY(plan_id,input_id,plot_id,geometry_version,window_id,scene_key,profile,observation_processing_id),
                FOREIGN KEY(plan_id) REFERENCES plans(plan_id))""",
            """CREATE TABLE IF NOT EXISTS windows (
                plan_id TEXT NOT NULL, input_id TEXT NOT NULL, window_id TEXT NOT NULL, plot_id TEXT NOT NULL,
                geometry_version TEXT NOT NULL, profile TEXT NOT NULL, candidate_snapshot_id TEXT NOT NULL,
                event_id TEXT, start_utc TEXT, end_exclusive_utc TEXT,
                status TEXT NOT NULL, reason TEXT,
                PRIMARY KEY(plan_id,input_id,window_id,plot_id,geometry_version,profile))""",
            """CREATE TABLE IF NOT EXISTS requests (
                request_hash TEXT PRIMARY KEY, request_json TEXT NOT NULL, created_utc TEXT NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS scenes (
                scene_key TEXT NOT NULL, metadata_sha256 TEXT NOT NULL, metadata_relpath TEXT NOT NULL,
                acquired_utc TEXT, published_utc TEXT, updated_utc TEXT, instrument TEXT,
                satellite_id TEXT, strip_id TEXT, scene_cloud_fraction REAL, is_active_metadata INTEGER NOT NULL,
                PRIMARY KEY(scene_key,metadata_sha256))""",
            """CREATE TABLE IF NOT EXISTS submissions (
                submission_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, plan_id TEXT NOT NULL,
                state TEXT NOT NULL, order_id TEXT, reason TEXT, created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL,
                FOREIGN KEY(request_hash) REFERENCES requests(request_hash), FOREIGN KEY(plan_id) REFERENCES plans(plan_id))""",
            """CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, submission_id TEXT NOT NULL,
                provider_state TEXT NOT NULL, local_status TEXT NOT NULL,
                receipt_relpath TEXT, manifest_relpath TEXT, updated_utc TEXT NOT NULL,
                FOREIGN KEY(submission_id) REFERENCES submissions(submission_id))""",
            """CREATE TABLE IF NOT EXISTS objects (
                source_sha256 TEXT PRIMARY KEY, relative_path TEXT NOT NULL UNIQUE, size_bytes INTEGER NOT NULL,
                media_type TEXT, created_utc TEXT NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS assets (
                asset_id TEXT PRIMARY KEY, scene_key TEXT NOT NULL, role TEXT NOT NULL, asset_type TEXT,
                processing_id TEXT NOT NULL, source_sha256 TEXT NOT NULL, relative_path TEXT NOT NULL,
                original_filename TEXT NOT NULL, media_type TEXT, size_bytes INTEGER NOT NULL,
                status TEXT NOT NULL, integrity_status TEXT NOT NULL, verified_utc TEXT NOT NULL,
                grid_id TEXT, crs_epsg INTEGER, crs_wkt TEXT, transform_encoding TEXT, transform_json TEXT,
                width INTEGER, height INTEGER, band_count INTEGER, header_relpath TEXT,
                UNIQUE(scene_key,role,processing_id,source_sha256),
                FOREIGN KEY(source_sha256) REFERENCES objects(source_sha256))""",
            """CREATE TABLE IF NOT EXISTS delivery_refs (
                request_hash TEXT NOT NULL, submission_id TEXT NOT NULL, order_id TEXT NOT NULL,
                provider_path TEXT NOT NULL, asset_id TEXT, provider_digest_algorithm TEXT,
                provider_digest TEXT, manifest_relpath TEXT NOT NULL,
                PRIMARY KEY(request_hash,order_id,provider_path))""",
            """CREATE TABLE IF NOT EXISTS observations (
                observation_id TEXT PRIMARY KEY, scene_key TEXT NOT NULL, profile TEXT NOT NULL,
                observation_processing_id TEXT NOT NULL, image_asset_id TEXT NOT NULL,
                quality_asset_id TEXT, xml_asset_id TEXT, metadata_asset_id TEXT NOT NULL,
                acquired_utc TEXT, integrity_status TEXT NOT NULL, committed_utc TEXT NOT NULL,
                UNIQUE(scene_key,profile,observation_processing_id,observation_id))""",
            """CREATE TABLE IF NOT EXISTS active_observations (
                scene_key TEXT NOT NULL, profile TEXT NOT NULL, observation_processing_id TEXT NOT NULL,
                observation_id TEXT NOT NULL, PRIMARY KEY(scene_key,profile,observation_processing_id),
                FOREIGN KEY(observation_id) REFERENCES observations(observation_id))""",
            """CREATE TABLE IF NOT EXISTS bands (
                asset_id TEXT NOT NULL, band_index INTEGER NOT NULL, band_name TEXT,
                dtype TEXT, nodata REAL, colorinterp TEXT, PRIMARY KEY(asset_id,band_index))""",
            """CREATE TABLE IF NOT EXISTS quality (
                qa_id TEXT PRIMARY KEY, input_id TEXT NOT NULL, plot_id TEXT NOT NULL,
                geometry_version TEXT NOT NULL, image_asset_id TEXT NOT NULL, quality_asset_id TEXT,
                image_committed INTEGER NOT NULL, image_integrity_status TEXT NOT NULL,
                udm2_present INTEGER NOT NULL, udm_version TEXT, qa_config_hash TEXT NOT NULL,
                requested_pixels INTEGER, observed_pixels INTEGER, classified_pixels INTEGER,
                valid_coverage_fraction REAL, quality_coverage_fraction REAL,
                clear_fraction REAL, cloud_fraction REAL, shadow_fraction REAL, haze_fraction REAL,
                snow_fraction REAL, unusable_fraction REAL, quality_reason TEXT, computed_utc TEXT NOT NULL)""",
        ]
        with self.connect() as db:
            for statement in statements:
                db.execute(statement)
            quality_columns = {row[1] for row in db.execute("PRAGMA table_info(quality)")}
            for name, declaration in (
                ("image_committed", "INTEGER NOT NULL DEFAULT 1"),
                ("image_integrity_status", "TEXT NOT NULL DEFAULT 'verified'"),
                ("udm2_present", "INTEGER NOT NULL DEFAULT 0"),
                ("udm_version", "TEXT"),
                ("qa_config_hash", "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in quality_columns:
                    db.execute(f"ALTER TABLE quality ADD COLUMN {name} {declaration}")

    def register_plan(self, plan: dict, window_rows: list[dict[str, str]]) -> None:
        plan_id = plan["plan_id"]
        profile = plan["profile"]
        geometry_version = plan["source_hashes"]["aois"][:16]
        with self.connect() as db:
            db.execute("""INSERT OR IGNORE INTO plans VALUES (?,?,?,?,?,?)""",
                       (plan_id, plan["input_id"], plan["candidate_snapshot_id"], profile,
                        canonical_json(plan), plan["created_utc"]))
            for member in plan["memberships"]:
                db.execute("""INSERT OR IGNORE INTO memberships VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    plan_id, member["input_id"], member["plot_id"], member["geometry_version"],
                    member["window_id"], member["scene_key"], member["profile"],
                    member["observation_processing_id"], member["aoi_id"], member["event_id"],
                    int(member["selected"]), member["selection_reason"], plan["candidate_snapshot_id"]))
            for window in window_rows:
                if window.get("source_kind") != "scenes":
                    continue
                end = datetime.fromisoformat(window["end_date"]).date()
                end_exclusive = datetime.combine(end, datetime.min.time(), tzinfo=timezone.utc).timestamp() + 86400
                end_text = datetime.fromtimestamp(end_exclusive, timezone.utc).isoformat().replace("+00:00", "Z")
                db.execute("""INSERT OR IGNORE INTO windows VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    plan_id, plan["input_id"], window["window_id"], window["plot_id"], geometry_version,
                    profile, plan["candidate_snapshot_id"], window.get("event_id") or "",
                    window["start_date"] + "T00:00:00Z", end_text, "pending", None))

    def plan(self, plan_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT plan_json FROM plans WHERE plan_id=?", (plan_id,)).fetchone()
        if not row:
            raise KeyError(f"Unknown plan: {plan_id}")
        return json.loads(row[0])

    def record_request(self, plan_id: str, request: dict) -> str:
        request_hash = digest(request)
        request_dir = self.root / "orders" / request_hash
        _atomic_json(request_dir / "request.json", request)
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO requests VALUES (?,?,?)",
                       (request_hash, canonical_json(request), utc_now()))
            if not db.execute("SELECT 1 FROM plans WHERE plan_id=?", (plan_id,)).fetchone():
                raise KeyError(f"Unknown plan: {plan_id}")
        return request_hash

    def validate_plan(self, plan: dict) -> None:
        if self.plan(plan["plan_id"]) != plan:
            raise ValueError("Requested source plan differs from the registered archive plan")
        if digest({key: value for key, value in plan.items()
                   if key not in {"plan_id", "created_utc"}})[:20] != plan["plan_id"]:
            raise ValueError("Source plan content hash mismatch")

    def start_submission(self, plan_id: str, request_hash: str, *, reason: str) -> str:
        submission_id = uuid.uuid4().hex
        now = utc_now()
        record = {"submission_id": submission_id, "request_hash": request_hash, "plan_id": plan_id,
                  "state": "submitting", "order_id": None, "reason": reason,
                  "created_utc": now, "updated_utc": now}
        with self.connect() as db:
            db.execute("INSERT INTO submissions VALUES (?,?,?,?,?,?,?,?)", tuple(record.values()))
        _atomic_json(self.root / "orders" / request_hash / "submissions" / f"{submission_id}.json", record)
        return submission_id

    def claim_submission(self, plan_id: str, request_hash: str, *, reason: str) -> tuple[dict, bool]:
        """Atomically reuse or claim one provider submission for a request."""
        now = utc_now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("""SELECT * FROM submissions WHERE request_hash=? AND plan_id=?
                                   ORDER BY created_utc DESC LIMIT 1""",
                                  (request_hash, plan_id)).fetchone()
            if existing:
                return dict(existing), False
            record = {"submission_id": uuid.uuid4().hex, "request_hash": request_hash,
                      "plan_id": plan_id, "state": "submitting", "order_id": None,
                      "reason": reason, "created_utc": now, "updated_utc": now}
            db.execute("INSERT INTO submissions VALUES (?,?,?,?,?,?,?,?)", tuple(record.values()))
        _atomic_json(self.root / "orders" / request_hash / "submissions" /
                     f"{record['submission_id']}.json", record)
        return record, True

    def update_submission(self, submission_id: str, *, state: str, order_id: str | None = None,
                          reason: str | None = None) -> None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM submissions WHERE submission_id=?", (submission_id,)).fetchone()
            if not row:
                raise KeyError(submission_id)
            values = dict(row)
            values.update(state=state, order_id=order_id if order_id is not None else row["order_id"],
                          reason=reason, updated_utc=utc_now())
            db.execute("""UPDATE submissions SET state=?,order_id=?,reason=?,updated_utc=?
                          WHERE submission_id=?""", (values["state"], values["order_id"], values["reason"],
                                                     values["updated_utc"], submission_id))
        _atomic_json(self.root / "orders" / values["request_hash"] / "submissions" /
                     f"{submission_id}.json", values)

    def record_order(self, submission_id: str, order: dict, *, local_status: str) -> Path:
        order_id = str(order["id"])
        with self.connect() as db:
            submission = db.execute("SELECT * FROM submissions WHERE submission_id=?", (submission_id,)).fetchone()
            if not submission:
                raise KeyError(submission_id)
            request_hash = submission["request_hash"]
        folder = self.root / "orders" / request_hash / "deliveries" / order_id
        receipt = {"request_hash": request_hash, "submission_id": submission_id, "order_id": order_id,
                   "provider_state": order.get("state", "unknown"), "local_status": local_status,
                   "updated_utc": utc_now()}
        _atomic_json(folder / "receipt.json", receipt)
        with self.connect() as db:
            db.execute("""INSERT INTO orders VALUES (?,?,?,?,?,?,?,?)
                          ON CONFLICT(order_id) DO UPDATE SET provider_state=excluded.provider_state,
                          local_status=excluded.local_status,receipt_relpath=excluded.receipt_relpath,
                          updated_utc=excluded.updated_utc""", (
                order_id, request_hash, submission_id, receipt["provider_state"], local_status,
                str((folder / "receipt.json").relative_to(self.root)).replace("\\", "/"), None, receipt["updated_utc"]))
        self.update_submission(submission_id, state="order_bound", order_id=order_id,
                               reason="provider_order_recorded")
        return folder

    def record_manifest(self, order_id: str, manifest: dict) -> Path:
        with self.connect() as db:
            order = db.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
            if not order:
                raise KeyError(order_id)
        path = self.root / "orders" / order["request_hash"] / "deliveries" / order_id / "manifest.json"
        if path.exists() and json.loads(path.read_text(encoding="utf-8")) != manifest:
            raise ValueError(f"Previously saved order manifest changed: {order_id}")
        _atomic_json(path, manifest)
        relpath = str(path.relative_to(self.root)).replace("\\", "/")
        with self.connect() as db:
            db.execute("UPDATE orders SET manifest_relpath=?,updated_utc=? WHERE order_id=?",
                       (relpath, utc_now(), order_id))
        return path

    def receive_object(self, stream, *, budget: TransferBudget, source_key: str,
                       original_filename: str, media_type: str | None,
                       expected_size: int | None, expected_sha256: str | None,
                       expected_md5: str | None = None,
                       max_asset_bytes: int, min_free_gib: int = 0) -> dict:
        """Stream one response body into an immutable object under a persistent budget."""
        if max_asset_bytes < 1 or expected_size is not None and expected_size < 0:
            raise ValueError("Invalid scene asset size limit")
        if expected_size is not None and expected_size > max_asset_bytes:
            budget.block(source_key, "asset_limit")
            raise BudgetExceeded(f"Asset exceeds limit: {expected_size}>{max_asset_bytes}")
        remaining = budget.remaining_bytes()
        if expected_size is not None and expected_size > remaining:
            budget.block(source_key, "source_budget_exhausted")
            raise BudgetExceeded(f"Asset exceeds remaining budget: {expected_size}>{remaining}")
        attempt_id, allowance = budget.reserve_up_to(source_key, expected_size or max_asset_bytes)
        incoming = self.root / "incoming" / str(attempt_id)
        incoming.mkdir(parents=True, exist_ok=False)
        part = incoming / "asset.part"
        received, source_hash = 0, hashlib.sha256()
        md5_hash = hashlib.md5() if expected_md5 else None
        complete, accounted = False, True
        try:
            with part.open("wb") as output:
                while received < allowance:
                    next_size = min(RECEIVE_BLOCK, allowance - received)
                    ensure_free_space(self.root, reserve_gib=min_free_gib, additional_bytes=next_size)
                    interrupted = None
                    try:
                        block = stream.read(next_size)
                    except IncompleteRead as exc:
                        block, interrupted = exc.partial, exc
                    if not block:
                        if interrupted is not None:
                            raise interrupted
                        complete = True
                        break
                    received += len(block)
                    accounted = False
                    budget.record(attempt_id, received)
                    accounted = True
                    output.write(block)
                    source_hash.update(block)
                    if md5_hash:
                        md5_hash.update(block)
                    if interrupted is not None:
                        raise interrupted
            if expected_size is not None:
                if received != expected_size:
                    raise RuntimeError(f"Source length mismatch: {received}!={expected_size}")
                complete = True
            elif received == allowance:
                budget.finish(attempt_id, state="blocked", reason="unknown_length_budget_boundary")
                raise BudgetExceeded("Unknown-length response reached the bounded allowance; file not published")
            if not complete:
                raise RuntimeError("Source response did not reach a verifiable end")
            source_sha256 = source_hash.hexdigest()
            if expected_sha256 and source_sha256.lower() != expected_sha256.lower():
                raise RuntimeError("Source SHA256 mismatch")
            if expected_md5 and md5_hash and md5_hash.hexdigest().lower() != expected_md5.lower():
                raise RuntimeError("Source MD5 mismatch")
            suffix = Path(original_filename).suffix.lower()
            if suffix not in {".tif", ".tiff", ".xml", ".json"}:
                suffix = ".bin"
            relative = Path("objects") / source_sha256[:2] / f"{source_sha256}{suffix}"
            destination = self.root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                if destination.stat().st_size != received or file_sha256(destination) != source_sha256:
                    raise RuntimeError(f"Existing immutable object is corrupt: {relative}")
                part.unlink()
            else:
                os.replace(part, destination)
            with self.connect() as db:
                db.execute("INSERT OR IGNORE INTO objects VALUES (?,?,?,?,?)",
                           (source_sha256, str(relative).replace("\\", "/"), received, media_type, utc_now()))
            budget.finish(attempt_id, state="committed")
            return {"source_sha256": source_sha256, "relative_path": str(relative).replace("\\", "/"),
                    "size_bytes": received, "attempt_id": attempt_id}
        except BudgetExceeded:
            raise
        except Exception as exc:
            # Uncertain accounting keeps the active reservation charged across retries.
            if accounted:
                budget.finish(attempt_id, state="failed", reason=type(exc).__name__)
            raise
        finally:
            shutil.rmtree(incoming, ignore_errors=True)

    def register_asset(self, *, scene_id: str, role: str, asset_type: str | None,
                       processing: dict, object_record: dict, original_filename: str,
                       media_type: str | None, profile: str) -> dict:
        if role not in {"image", "quality", "xml", "metadata"}:
            raise ValueError(f"Unknown scene asset role: {role}")
        validate_asset_type(profile, role, asset_type)
        source_sha256 = object_record["source_sha256"]
        processing_id = digest(processing)
        scene_key = f"PSScene:{scene_id}"
        asset_id = digest({"scene_key": scene_key, "role": role, "asset_type": asset_type,
                           "processing_id": processing_id, "source_sha256": source_sha256})
        path = self.root / object_record["relative_path"]
        raster = {}
        band_rows = []
        if role in {"image", "quality"}:
            import rasterio
            with rasterio.open(path) as source:
                transform = affine6(source.transform)
                crs_wkt = source.crs.to_wkt() if source.crs else ""
                raster = {"grid_id": grid_identity(crs_wkt, transform, source.width, source.height),
                          "crs_epsg": source.crs.to_epsg() if source.crs else None,
                          "crs_wkt": crs_wkt, "transform_encoding": TRANSFORM_ENCODING,
                          "transform": transform, "width": source.width, "height": source.height,
                          "band_count": source.count}
                config = profile_config(profile)
                names = config["bands"] if role == "image" else tuple(f"udm2_{i}" for i in range(1, source.count + 1))
                # Some ortho_visual deliveries include an explicit transparency band.
                # Preserve RGBA as delivered; never reinterpret an analytic NIR band as alpha.
                if (role == "image" and profile == "visual" and source.count == 4
                        and tuple(c.name for c in source.colorinterp) == ("red", "green", "blue", "alpha")
                        and source.dtypes == ("uint8",) * 4):
                    names = (*names, "alpha")
                if role == "image" and source.count != len(names):
                    raise ValueError(f"{profile} image requires {len(config['bands'])} bands, found {source.count}")
                for index in range(1, source.count + 1):
                    band_rows.append((asset_id, index, names[index - 1], source.dtypes[index - 1],
                                      source.nodatavals[index - 1], source.colorinterp[index - 1].name))
        header = {"schema_version": SCHEMA_VERSION, "asset_id": asset_id, "scene_key": scene_key,
                  "role": role, "asset_type": asset_type, "profile_context": profile,
                  "processing_id": processing_id, "source_sha256": source_sha256,
                  "relative_path": object_record["relative_path"], "original_filename": original_filename,
                  "media_type": media_type, **raster}
        header_path = self.root / "provenance" / "assets" / f"{asset_id}.json"
        _atomic_json(header_path, header)
        with self.connect() as db:
            db.execute("""INSERT OR IGNORE INTO assets VALUES (
                ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                asset_id, scene_key, role, asset_type, processing_id, source_sha256,
                object_record["relative_path"], original_filename, media_type, object_record["size_bytes"],
                "verified", "verified", utc_now(), raster.get("grid_id"), raster.get("crs_epsg"),
                raster.get("crs_wkt"), raster.get("transform_encoding"),
                json.dumps(raster.get("transform")) if raster else None, raster.get("width"),
                raster.get("height"), raster.get("band_count"),
                str(header_path.relative_to(self.root)).replace("\\", "/")))
            db.executemany("INSERT OR IGNORE INTO bands VALUES (?,?,?,?,?,?)", band_rows)
        if role == "metadata":
            self._register_scene_metadata(scene_key, source_sha256, object_record["relative_path"], path)
        return header

    def _register_scene_metadata(self, scene_key: str, source_sha256: str,
                                 relative_path: str, path: Path) -> None:
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("Item metadata is not valid UTF-8 JSON") from exc
        properties = item.get("properties") or {}
        acquired = properties.get("acquired")
        cloud = properties.get("cloud_cover")
        if cloud is not None:
            cloud = float(cloud)
            cloud = cloud / 100.0 if cloud > 1 else cloud
        with self.connect() as db:
            db.execute("UPDATE scenes SET is_active_metadata=0 WHERE scene_key=?", (scene_key,))
            db.execute("""INSERT OR REPLACE INTO scenes VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (
                scene_key, source_sha256, relative_path, acquired, properties.get("published"),
                properties.get("updated"), properties.get("instrument"), properties.get("satellite_id"),
                properties.get("strip_id"), cloud, 1))

    def record_delivery(self, *, request_hash: str, submission_id: str, order_id: str,
                        provider_path: str, asset_id: str | None,
                        digest_algorithm: str | None, provider_digest: str | None) -> None:
        manifest = Path("orders") / request_hash / "deliveries" / order_id / "manifest.json"
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO delivery_refs VALUES (?,?,?,?,?,?,?,?)", (
                request_hash, submission_id, order_id, provider_path, asset_id,
                digest_algorithm, provider_digest, str(manifest).replace("\\", "/")))

    def commit_observation(self, *, scene_id: str, profile: str, processing: dict,
                           roles: dict[str, str], acquired_utc: str | None = None) -> str:
        config = profile_config(profile)
        missing = set(config["required_roles"]) - set(roles)
        if missing:
            raise ValueError("Observation is missing roles: " + ", ".join(sorted(missing)))
        with self.connect() as db:
            assets = {row["role"]: row for row in db.execute(
                f"SELECT * FROM assets WHERE asset_id IN ({','.join('?' for _ in roles)})", tuple(roles.values()))}
            if any(role not in assets or assets[role]["asset_id"] != asset_id
                   for role, asset_id in roles.items()):
                raise ValueError("Observation references an unknown or mismatched asset role")
            scene_key = f"PSScene:{scene_id}"
            observation_processing_id = digest(processing)
            if any(row["scene_key"] != scene_key or row["integrity_status"] != "verified" for row in assets.values()):
                raise ValueError("Observation assets must be verified and belong to one scene")
            if any(row["processing_id"] != observation_processing_id for row in assets.values()):
                raise ValueError("Observation assets must match the observation processing identity")
            for role, asset in assets.items():
                validate_asset_type(profile, role, asset["asset_type"])
            if config["quality_asset_type"] and assets["image"]["grid_id"] != assets["quality"]["grid_id"]:
                raise ValueError("Image and UDM2 grids differ; align only as a derived result")
            observation_id = digest({"scene_key": scene_key, "profile": profile,
                                     "observation_processing_id": observation_processing_id,
                                     "roles": sorted(roles.items())})
            if acquired_utc is None:
                metadata_row = db.execute("""SELECT acquired_utc FROM scenes WHERE scene_key=?
                                             AND is_active_metadata=1""", (scene_key,)).fetchone()
                acquired_utc = metadata_row[0] if metadata_row else None
            db.execute("""INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (
                observation_id, scene_key, profile, observation_processing_id, roles["image"],
                roles.get("quality"), roles.get("xml"), roles["metadata"], acquired_utc,
                "verified", utc_now()))
            db.execute("""INSERT INTO active_observations VALUES (?,?,?,?)
                          ON CONFLICT(scene_key,profile,observation_processing_id)
                          DO UPDATE SET observation_id=excluded.observation_id""",
                       (scene_key, profile, observation_processing_id, observation_id))
        evidence = {"schema_version": SCHEMA_VERSION, "observation_id": observation_id,
                    "scene_key": scene_key, "profile": profile,
                    "observation_processing_id": observation_processing_id, "roles": roles,
                    "integrity_status": "verified", "committed_utc": utc_now()}
        _atomic_json(self.root / "provenance" / "observations" / f"{observation_id}.json", evidence)
        return observation_id

    def status(self, plan_id: str) -> dict:
        plan = self.plan(plan_id)
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM plans WHERE plan_id=?", (plan_id,)).fetchone():
                raise KeyError(plan_id)
            members = [dict(row) for row in db.execute(
                "SELECT * FROM memberships WHERE plan_id=? ORDER BY window_id,scene_key", (plan_id,))]
            selected = [row for row in members if row["selected"]]
            selected_scenes = {(row["scene_key"], row["observation_processing_id"])
                               for row in selected}
            profile = db.execute("SELECT profile FROM plans WHERE plan_id=?", (plan_id,)).fetchone()[0]
            required_roles = set(profile_config(profile)["required_roles"])
            assets = [dict(row) for row in db.execute("SELECT * FROM assets")]
            verified_by_scene = {}
            for asset in assets:
                if asset["integrity_status"] == "verified":
                    verified_by_scene.setdefault(
                        (asset["scene_key"], asset["processing_id"]), set()).add(asset["role"])
            observations = {(row[0], row[1]) for row in db.execute(
                """SELECT scene_key,observation_processing_id FROM observations
                   WHERE profile=? AND integrity_status='verified'""", (profile,))}
        complete_scenes = {identity for identity in selected_scenes
                           if required_roles <= verified_by_scene.get(identity, set())
                           and identity in observations}
        budget = TransferBudget(
            self.root, canary_id=plan_id,
            budget_bytes=int(plan["budget"]["hard_source_byte_upper_bound"])).report()
        attempt_states = {}
        for attempt in budget["attempts"]:
            attempt_states[attempt["state"]] = attempt_states.get(attempt["state"], 0) + 1
        return {"plan_id": plan_id, "profile": profile, "membership_rows": len(members),
                "selected_membership_rows": len(selected), "selected_scene_count": len(selected_scenes),
                "complete_scene_count": len(complete_scenes),
                "pending_scene_count": len(selected_scenes - complete_scenes),
                "complete": selected_scenes == complete_scenes and bool(selected_scenes),
                "budget_bytes": budget["budget_bytes"],
                "budget_used_or_reserved_bytes": budget["used_or_reserved_bytes"],
                "budget_remaining_bytes": budget["remaining_bytes"],
                "transfer_attempt_states": attempt_states}
