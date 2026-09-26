"""Integrity checks for one frozen PSScene plan and its archive."""

from __future__ import annotations

from .scene_archive import SceneArchive, file_sha256
from .scene_index import read_snapshot


def verify_plan(archive: SceneArchive, plan_id: str, *, snapshot: str | None = None) -> dict:
    status = archive.status(plan_id)
    object_results = []
    with archive.connect() as db:
        assets = [dict(row) for row in db.execute("""SELECT DISTINCT a.* FROM assets a
            JOIN memberships m ON m.scene_key=a.scene_key
             AND m.observation_processing_id=a.processing_id
            WHERE m.plan_id=? AND m.selected=1""", (plan_id,))]
    for asset in assets:
        path = archive.root / asset["relative_path"]
        valid = path.is_file() and path.stat().st_size == asset["size_bytes"]
        if valid:
            valid = file_sha256(path) == asset["source_sha256"]
        object_results.append({"asset_id": asset["asset_id"], "relative_path": asset["relative_path"],
                               "status": "verified" if valid else "corrupt_or_missing"})
    frozen, snapshot_complete = None, False
    if snapshot is not None or (archive.root / "index" / "CURRENT.json").exists():
        frozen, manifest, tables = read_snapshot(archive.root, snapshot)
        windows = [row for row in tables["windows"] if row["plan_id"] == plan_id
                   and row["required_observation_count"]]
        snapshot_complete = bool(plan_id in manifest["plan_ids"] and windows
                                 and all(row["status"] == "complete" for row in windows))
    report = {**status, "snapshot": frozen.name if frozen else None,
              "snapshot_complete": snapshot_complete,
              "verified_asset_files": sum(row["status"] == "verified" for row in object_results),
              "corrupt_asset_files": sum(row["status"] != "verified" for row in object_results),
              "assets": object_results}
    report["accepted"] = bool(status["complete"] and not report["corrupt_asset_files"] and snapshot_complete)
    return report
