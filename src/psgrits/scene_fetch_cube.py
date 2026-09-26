"""Optional TIFF-to-cube continuation of one recoverable Scenes download batch."""

from __future__ import annotations

import json
import math
from contextlib import nullcontext
from pathlib import Path

from .cube import _store_lock
from .resource_guard import BudgetExceeded, ensure_free_space
from .scene_archive import _atomic_json, file_sha256
from .scene_products import digest, profile_config


def _checkpoint(path: Path, state: dict) -> None:
    state["state_sha256"] = digest({key: value for key, value in state.items() if key != "state_sha256"})
    _atomic_json(path, state)


def _verified_observations(archive, plan, scene_ids):
    with archive.connect() as db:
        rows = db.execute("""SELECT o.scene_key,o.observation_id FROM active_observations a
                             JOIN observations o ON o.observation_id=a.observation_id
                             WHERE o.profile=? AND o.observation_processing_id=?
                               AND o.integrity_status='verified'""",
                          (plan["profile"], digest({"extent_mode": plan["extent_mode"]})))
        found = {row[0].removeprefix("PSScene:"): row[1] for row in rows}
    return {scene_id: found[scene_id] for scene_id in scene_ids if scene_id in found}


def fetch_with_cube(*, client_factory, archive, plan: dict, root: Path,
                    grid_spec: dict | None, max_items: int, poll_seconds: int,
                    max_wait_seconds: int, execute: bool, chunk_size: int = 512,
                    max_output_bytes: int, max_slices: int = 10000, min_free_gib: float = 1,
                    basemap_root: Path | None = None,
                    basemap_representation_id: str | None = None) -> dict:
    """Keep raw delivery and derived publication independent, resuming before new orders."""
    from . import scene_cube
    from .scene_cube_plan import (
        _estimated_slice_bytes, _grid, _grid_polygon, _project_geometry,
        build_cube_plan, prepare_grid_spec, preflight_grid, software_versions,
    )
    from .scene_index import _archive_path, publish_snapshot
    from .scene_orders import fetch_plan
    from .scene_quality import load_research_polygons

    try:
        from shapely.geometry import shape
        from zarr.codecs import BloscCodec  # noqa: F401 -- fail before placing a paid order
        import pyarrow.parquet  # noqa: F401
        software = software_versions()
    except ImportError as exc:
        raise RuntimeError("Scene cube dependencies are unavailable; install .[quad,scenes] first") from exc
    root, source_root = Path(root).resolve(), archive.root.resolve()
    if root.is_relative_to(source_root) or source_root.is_relative_to(root):
        raise ValueError("Scene cube output must be separate and non-nested with the TIFF archive")
    if root.exists() and not root.is_dir():
        raise ValueError("Scene cube output must be a directory")
    scene_cube._check_root(root)
    if (type(max_items) is not int or not 1 <= max_items <= 500
            or type(chunk_size) is not int or not 1 <= chunk_size <= 2048
            or type(max_output_bytes) is not int or max_output_bytes < 1
            or type(max_slices) is not int or max_slices < 1
            or not math.isfinite(min_free_gib) or min_free_gib < 0):
        raise ValueError("Invalid Scene batch, cube chunk size or resource budget")
    archive.validate_plan(plan)
    aoi_path = _archive_path(source_root, f"inputs/{plan['input_id']}/download_aois.geojson")
    if file_sha256(aoi_path) != plan["source_hashes"]["aois"]:
        raise ValueError("Frozen source AOI hash mismatch")
    if json.loads(aoi_path.read_text("utf-8-sig")).get("crs") is not None:
        raise ValueError("Source AOIs must use RFC 7946 WGS84 GeoJSON")
    polygons = load_research_polygons(aoi_path)
    plot_ids = {member["plot_id"] for member in plan["memberships"] if member["selected"]}
    spec = prepare_grid_spec(grid_spec, basemap_root=basemap_root,
                             basemap_representation_id=basemap_representation_id)
    geometries = [shape(polygons[plot_id]["geometry"]) for plot_id in sorted(plot_ids)]
    admission = preflight_grid(spec, geometries)
    target = _grid(spec)
    if spec["kind"] == "explicit" and not any(
            _project_geometry(geometry, "EPSG:4326", spec["crs"]).intersection(_grid_polygon(target)).area > 0
            for geometry in geometries):
        raise ValueError("The explicit target grid has no positive-area intersection with selected AOIs")
    bands = profile_config(plan["profile"])["bands"]
    # One-byte samples form a lower bound even before the provider's actual TIFF headers arrive.
    smallest_source = {"header": {"count": len(bands), "bands": [{"dtype": "uint8"} for _ in bands]}}
    minimum_bytes = _estimated_slice_bytes(smallest_source, target, chunk_size)
    if max_output_bytes < minimum_bytes:
        raise BudgetExceeded("Cube byte budget cannot cover even one minimum planned slice; no order will be submitted")
    ensure_free_space(root, reserve_gib=min_free_gib, additional_bytes=minimum_bytes)
    ensure_free_space(source_root, reserve_gib=plan["budget"]["min_free_gib"])
    config = {"grid_spec": spec, "chunk_size": chunk_size, "max_output_bytes": max_output_bytes,
              "max_slices": max_slices, "min_free_gib": min_free_gib, "software": software}
    archive_id = json.loads((source_root / "archive.json").read_text("utf-8"))["archive_id"]
    identity = {"source_archive_id": archive_id, "source_plan_id": plan["plan_id"], "config": config}
    workflow_id = digest(identity)
    state_path = root / "workflows" / f"{workflow_id}.json"
    # ponytail: one lock per workflow includes delivery; finer parallel batches need a scheduler.
    with _store_lock(root / "locks" / f"fetch-{workflow_id}.lock") if execute else nullcontext():
        state = json.loads(state_path.read_text("utf-8")) if state_path.exists() else {
            "format": "psgrits-scene-fetch-cube", "schema_version": 1, "workflow_id": workflow_id,
            **identity, "completed_scene_ids": [], "batch_scene_ids": [], "phase": "ready"}
        if state_path.exists() and state.get("state_sha256") != digest({
                key: value for key, value in state.items() if key != "state_sha256"}):
            raise ValueError("Scene fetch/cube checkpoint content hash mismatch")
        if (state.get("format") != "psgrits-scene-fetch-cube" or state.get("schema_version") != 1
                or state.get("workflow_id") != workflow_id
                or any(state.get(key) != value for key, value in identity.items())
                or state.get("phase") not in {"ready", "download", "cube"}):
            raise ValueError("Invalid or incompatible Scene fetch/cube checkpoint")
        completed, batch = state["completed_scene_ids"], state["batch_scene_ids"]
        if (len(set(completed)) != len(completed) or len(set(batch)) != len(batch)
                or set(completed) & set(batch)
                or not set(completed + batch) <= set(plan["selected_scene_ids"])
                or len(batch) > 500 or (state["phase"] == "ready") != (not batch)):
            raise ValueError("Scene fetch/cube checkpoint contains invalid batch membership")
        if not batch:
            batch = [scene_id for scene_id in plan["selected_scene_ids"] if scene_id not in completed][:max_items]
        base = {"plan_id": plan["plan_id"], "scene_ids": [], "scene_count": 0,
                "executed": False, "workflow_id": workflow_id}
        if not batch:
            return {**base, "complete": True, "cube": {"complete": True, "output": str(root)}}
        if state["phase"] == "ready":
            known = _verified_observations(archive, plan, batch)
            download_batch = [scene_id for scene_id in batch if scene_id not in known]
        else:
            # Legacy download checkpoints froze the whole batch: preserve that request on retry.
            download_batch = state.get("download_scene_ids", batch if state["phase"] == "download" else [])
        if (not isinstance(download_batch, list) or len(set(download_batch)) != len(download_batch)
                or not set(download_batch) <= set(batch)):
            raise ValueError("Scene fetch/cube checkpoint contains an invalid download subset")
        preview = (fetch_plan(None, archive=archive, plan=plan, max_items=max_items,
                              poll_seconds=poll_seconds, max_wait_seconds=max_wait_seconds,
                              execute=False, batch_scene_ids=download_batch)
                   if download_batch and state["phase"] != "cube" else base)
        if not execute:
            return {**preview, "workflow_id": workflow_id,
                    "cube": {"execute": False, "output": str(root), "batch_scene_ids": batch,
                             "download_scene_ids": download_batch,
                             "phase": state["phase"], "grid_admission": admission,
                             "budget_bytes": max_output_bytes}}
        if state["phase"] == "ready":
            state.update(phase="download", batch_scene_ids=batch, download_scene_ids=download_batch)
            _checkpoint(state_path, state)
        if state["phase"] == "download":
            if preview["scene_count"] and archive.status(plan["plan_id"])["budget_remaining_bytes"] <= 0:
                raise BudgetExceeded("Frozen Scene source-transfer budget is exhausted; no order will be submitted")
            client = client_factory() if preview["scene_count"] else None
            result = (fetch_plan(client, archive=archive, plan=plan, max_items=max_items,
                                 poll_seconds=poll_seconds, max_wait_seconds=max_wait_seconds,
                                 execute=True, batch_scene_ids=download_batch)
                      if download_batch else {**base, "message": "Using the existing verified TIFF batch; no Planet request"})
            observation_ids = list(_verified_observations(archive, plan, batch).values())
            if len(observation_ids) != len(batch):
                raise RuntimeError("The frozen download batch has not committed all verified observations")
            snapshot = publish_snapshot(archive)
            state.update(phase="cube", observation_ids=observation_ids, snapshot=snapshot.name)
            _checkpoint(state_path, state)
        else:
            result = {**base, "message": "Resuming the committed TIFF batch; no Planet request"}
        try:
            cube_plan, path = build_cube_plan(
                source_root=source_root, root=root, source_plan_id=plan["plan_id"],
                snapshot=state["snapshot"], observation_ids=state["observation_ids"],
                grid_spec=spec, chunk_size=chunk_size, max_output_bytes=max_output_bytes,
                max_slices=max_slices, min_free_gib=min_free_gib,
                basemap_root=basemap_root, basemap_representation_id=basemap_representation_id)
            if {source["scene_key"].removeprefix("PSScene:") for source in cube_plan["sources"].values()} != set(batch):
                raise ValueError("Frozen cube observations differ from the checkpoint's download batch")
            cube_result = scene_cube.ingest_plan(cube_plan, source_root=source_root, root=root)
        except (ValueError, RuntimeError, OSError, MemoryError) as exc:
            raise RuntimeError(f"Cube continuation failed; verified TIFFs remain preserved. "
                               f"Repeat the same scene-fetch command to resume this batch: {exc}") from exc
        result.update(snapshot=state["snapshot"], workflow_id=workflow_id,
                      cube={**cube_result, "plan": str(path), "output": str(root),
                            "batch_scene_ids": batch, "download_scene_ids": download_batch,
                            "executed": True, "complete": True})
        state.update(phase="ready", completed_scene_ids=completed + batch, batch_scene_ids=[])
        for key in ("observation_ids", "snapshot", "download_scene_ids"):
            state.pop(key, None)
        _checkpoint(state_path, state)
        result["complete"] = len(state["completed_scene_ids"]) == len(plan["selected_scene_ids"])
        return result
