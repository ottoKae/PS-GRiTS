"""Batched PSScene Orders delivery into the immutable TIFF archive."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .core import API, PlanetAPIError
from .resource_guard import BudgetExceeded, TransferBudget
from .scene_archive import SceneArchive, file_sha256
from .scene_products import digest, profile_config


def order_request(plan: dict, scene_ids: list[str]) -> dict:
    if not scene_ids:
        raise ValueError("Scene order requires at least one item")
    if len(scene_ids) > 500:
        raise ValueError("A PSScene order cannot exceed 500 item IDs")
    config = profile_config(plan["profile"])
    request = {
        "name": "psgrits-scenes-" + digest({"plan_id": plan["plan_id"], "scene_ids": sorted(scene_ids)})[:16],
        "source_type": "scenes",
        "products": [{"item_ids": sorted(scene_ids), "item_type": config["item_type"],
                      "product_bundle": config["product_bundle"]}],
    }
    if plan["extent_mode"] == "clip":
        raise ValueError("Shared clip AOI is not yet frozen in this plan; use full_scene")
    return request


def _result(order: dict, name: str) -> dict:
    normalized = name.replace("\\", "/")
    matches = [entry for entry in ((order.get("_links") or {}).get("results") or [])
               if entry.get("name", "").replace("\\", "/").endswith("/" + normalized)
               or entry.get("name", "").replace("\\", "/") == normalized]
    if len(matches) != 1 or not matches[0].get("location"):
        raise RuntimeError(f"Order result missing or ambiguous: {name}")
    return matches[0]


def _provider_digest(entry: dict) -> tuple[str | None, str | None]:
    digests = entry.get("digests") or {}
    for algorithm in ("sha256", "md5"):
        if digests.get(algorithm):
            return algorithm, str(digests[algorithm]).lower()
    return None, None


def _annotation(entry: dict, name: str) -> str | None:
    annotations = entry.get("annotations") or {}
    return annotations.get(name) or annotations.get("planet/" + name)


def classify_delivery(entry: dict, selected_scene_ids: list[str]) -> tuple[str, str, str | None]:
    """Return scene_id, role and official asset type without inventing metadata asset types."""
    provider_path = str(entry.get("path") or "").replace("\\", "/")
    scene_id = _annotation(entry, "item_id")
    asset_type = _annotation(entry, "asset_type")
    if not scene_id:
        hits = [item for item in selected_scene_ids if item in provider_path]
        if len(hits) == 1:
            scene_id = hits[0]
    if not scene_id and len(selected_scene_ids) == 1:
        scene_id = selected_scene_ids[0]
    if not scene_id:
        raise ValueError(f"Cannot associate delivery path with a scene: {provider_path}")
    lower = provider_path.lower()
    if asset_type == "ortho_udm2" or "udm2" in lower:
        role = "quality"
    elif asset_type and asset_type.endswith("_xml") or lower.endswith(".xml"):
        role = "xml"
    elif asset_type and ("analytic" in asset_type or asset_type == "ortho_visual"):
        role = "image"
    elif lower.endswith(".json"):
        role, asset_type = "metadata", None
    else:
        raise ValueError(f"Unknown delivery role for {provider_path}")
    return scene_id, role, asset_type


def _download_entry(client, archive: SceneArchive, budget: TransferBudget, *, order_id: str,
                    order: dict, entry: dict, max_asset_bytes: int, min_free_gib: int) -> tuple[dict, dict]:
    provider_path = str(entry["path"]).replace("\\", "/")
    result = _result(order, provider_path)
    algorithm, provider_digest = _provider_digest(entry)
    expected_sha = provider_digest if algorithm == "sha256" else None
    expected_md5 = provider_digest if algorithm == "md5" else None
    for attempt in range(2):
        try:
            with client.open_download(result["location"]) as response:
                return archive.receive_object(
                    response, budget=budget, source_key=f"{order_id}|{provider_path}|{attempt}",
                    original_filename=Path(provider_path).name, media_type=entry.get("media_type"),
                    expected_size=entry.get("size"), expected_sha256=expected_sha,
                    expected_md5=expected_md5,
                    max_asset_bytes=max_asset_bytes, min_free_gib=min_free_gib), order
        except PlanetAPIError as exc:
            if exc.status_code not in {401, 403} or attempt:
                raise
            order = client.json("GET", API + f"/compute/ops/orders/v2/{order_id}")
            result = _result(order, provider_path)
        except BudgetExceeded:
            raise
        except (OSError, RuntimeError):
            if attempt:
                raise
    raise RuntimeError("Delivery link refresh loop exhausted")


def fetch_plan(client, *, archive: SceneArchive, plan: dict, max_items: int,
               poll_seconds: int, max_wait_seconds: int, execute: bool,
               batch_scene_ids: list[str] | None = None) -> dict:
    """Create or resume one bounded batch from a frozen scene plan."""
    archive.validate_plan(plan)
    if type(max_items) is not int or not 1 <= max_items <= 500:
        raise ValueError("Scene batch size must be between 1 and 500")
    status = archive.status(plan["plan_id"])
    with archive.connect() as db:
        processing_id = digest({"extent_mode": plan["extent_mode"]})
        complete = {row[0].removeprefix("PSScene:") for row in db.execute(
            """SELECT o.scene_key FROM active_observations a
               JOIN observations o ON o.observation_id=a.observation_id WHERE o.profile=?
               AND o.observation_processing_id=? AND o.integrity_status='verified'""",
            (plan["profile"], processing_id))}
        unfinished = db.execute("""SELECT r.request_json,s.request_hash FROM submissions s
                                   JOIN requests r ON r.request_hash=s.request_hash
                                   WHERE s.plan_id=? AND s.state!='verified'
                                   ORDER BY s.created_utc,s.submission_id LIMIT 1""",
                                (plan["plan_id"],)).fetchone()
    if unfinished:
        frozen_request = json.loads(unfinished["request_json"])
        frozen_ids = frozen_request["products"][0]["item_ids"]
        if (digest(frozen_request) != unfinished["request_hash"]
                or not set(frozen_ids) <= set(plan["selected_scene_ids"])
                or frozen_request != order_request(plan, frozen_ids)):
            raise ValueError("Unfinished submission differs from its frozen plan request")
        if batch_scene_ids is not None and sorted(batch_scene_ids) != sorted(frozen_ids):
            raise ValueError("Resume the unfinished submission's frozen batch before selecting another batch")
        batch_scene_ids = frozen_ids
    if batch_scene_ids is not None:
        if (not batch_scene_ids or len(batch_scene_ids) > 500
                or len(set(batch_scene_ids)) != len(batch_scene_ids)
                or not set(batch_scene_ids) <= set(plan["selected_scene_ids"])):
            raise ValueError("Frozen batch must contain 1..500 distinct selected scenes")
        # Keep the original request identity when a delivery only partly committed.
        pending = list(batch_scene_ids) if unfinished or set(batch_scene_ids) - complete else []
    else:
        pending = [scene_id for scene_id in plan["selected_scene_ids"] if scene_id not in complete][:max_items]
    if not pending:
        return {"plan_id": plan["plan_id"], "scene_ids": [], "scene_count": 0,
                "executed": False, "complete": status["complete"],
                "message": "No pending selected scenes"}
    request = order_request(plan, pending)
    request_hash = archive.record_request(plan["plan_id"], request)
    preview = {"plan_id": plan["plan_id"], "request_hash": request_hash,
               "scene_ids": pending, "scene_count": len(pending), "executed": False}
    if not execute:
        return preview
    if status["budget_remaining_bytes"] <= 0:
        raise BudgetExceeded("Frozen Scene source-transfer budget is exhausted; no order will be submitted")
    config = profile_config(plan["profile"])
    budget_cfg = plan["budget"]
    budget = TransferBudget(archive.root, canary_id=plan["plan_id"],
                            budget_bytes=int(budget_cfg["hard_source_byte_upper_bound"]))
    with archive.connect() as db:
        row = db.execute("""SELECT * FROM submissions WHERE request_hash=? AND plan_id=?
                         ORDER BY created_utc DESC LIMIT 1""",
                         (request_hash, plan["plan_id"])).fetchone()
        existing = dict(row) if row else None
    if existing is None:
        required_assets = {value for value in (config["image_asset_type"], config["quality_asset_type"],
                                                config["xml_asset_type"]) if value}
        unavailable = {}
        for scene_id in pending:
            assets = client.json("GET", API + f"/data/v1/item-types/PSScene/items/{scene_id}/assets")
            missing = sorted(required_assets - set(assets))
            if missing:
                unavailable[scene_id] = missing
        if unavailable:
            raise ValueError("Selected scenes do not satisfy the frozen profile: " +
                             json.dumps(unavailable, sort_keys=True))
        existing, claimed = archive.claim_submission(
            plan["plan_id"], request_hash, reason="initial_plan_batch")
    else:
        claimed = False
    if not claimed and not existing["order_id"]:
        raise RuntimeError("Previous POST outcome is unknown; reconcile that submission before retrying")
    if not claimed and existing["order_id"]:
        submission_id, order_id = existing["submission_id"], existing["order_id"]
        order = client.json("GET", API + f"/compute/ops/orders/v2/{order_id}")
    else:
        submission_id = existing["submission_id"]
        try:
            order = client.json("POST", API + "/compute/ops/orders/v2", request)
        except Exception:
            archive.update_submission(submission_id, state="post_unknown", reason="post_result_unknown")
            raise
        order_id = str(order["id"])
        archive.record_order(submission_id, order, local_status="waiting")
    deadline = time.monotonic() + max_wait_seconds
    while order.get("state") not in {"success", "partial", "failed", "cancelled"}:
        if time.monotonic() >= deadline:
            archive.record_order(submission_id, order, local_status="wait_deferred")
            raise TimeoutError(f"Order {order_id} still {order.get('state', 'unknown')}; resume the same order")
        time.sleep(min(poll_seconds, max(0.0, deadline - time.monotonic())))
        order = client.json("GET", API + f"/compute/ops/orders/v2/{order_id}")
        archive.record_order(submission_id, order, local_status="waiting")
    if order.get("state") != "success":
        archive.record_order(submission_id, order, local_status="blocked")
        raise RuntimeError(f"Order {order_id} ended in state {order.get('state')}")
    manifest_result = _result(order, "manifest.json")
    with client.open_download(manifest_result["location"]) as response:
        manifest_object = archive.receive_object(
            response, budget=budget, source_key=f"{order_id}|manifest.json",
            original_filename="manifest.json", media_type="application/json",
            expected_size=int(manifest_result["size"]) if manifest_result.get("size") is not None else None,
            expected_sha256=None, max_asset_bytes=int(budget_cfg["max_asset_bytes"]),
            min_free_gib=int(budget_cfg["min_free_gib"]))
    manifest = json.loads((archive.root / manifest_object["relative_path"]).read_text(encoding="utf-8"))
    archive.record_manifest(order_id, manifest)
    roles_by_scene: dict[str, dict[str, str]] = {scene_id: {} for scene_id in pending}
    delivery_rows = []
    for entry in manifest.get("files", []):
        if str(entry.get("path", "")).replace("\\", "/").endswith("manifest.json"):
            continue
        scene_id, role, asset_type = classify_delivery(entry, pending)
        with archive.connect() as db:
            saved = db.execute("""SELECT a.*,d.provider_digest_algorithm,d.provider_digest
                                  FROM delivery_refs d JOIN assets a ON a.asset_id=d.asset_id
                                  WHERE d.order_id=? AND d.provider_path=?
                                    AND a.integrity_status='verified'""",
                               (order_id, str(entry["path"]))).fetchone()
        asset = dict(saved) if saved else None
        if asset is not None:
            from .scene_index import _archive_path
            path = _archive_path(archive.root, asset["relative_path"])
            if (asset["scene_key"] != f"PSScene:{scene_id}" or asset["role"] != role
                    or asset["asset_type"] != asset_type or not path.is_file()
                    or asset["processing_id"] != processing_id
                    or (asset["provider_digest_algorithm"], asset["provider_digest"]) != _provider_digest(entry)
                    or (entry.get("size") is not None and int(entry["size"]) != asset["size_bytes"])
                    or path.stat().st_size != asset["size_bytes"]
                    or file_sha256(path) != asset["source_sha256"]):
                raise ValueError(f"Previously verified delivery changed: {entry['path']}")
        else:
            object_record, order = _download_entry(
                client, archive, budget, order_id=order_id, order=order, entry=entry,
                max_asset_bytes=int(budget_cfg["max_asset_bytes"]),
                min_free_gib=int(budget_cfg["min_free_gib"]))
            asset = archive.register_asset(scene_id=scene_id, role=role, asset_type=asset_type,
                                           processing={"extent_mode": plan["extent_mode"]},
                                           object_record=object_record,
                                           original_filename=Path(str(entry["path"])).name,
                                           media_type=entry.get("media_type"), profile=plan["profile"])
        roles_by_scene[scene_id][role] = asset["asset_id"]
        algorithm, provider_digest = _provider_digest(entry)
        archive.record_delivery(request_hash=request_hash, submission_id=submission_id, order_id=order_id,
                                provider_path=str(entry["path"]), asset_id=asset["asset_id"],
                                digest_algorithm=algorithm, provider_digest=provider_digest)
        delivery_rows.append({"request_hash": request_hash, "submission_id": submission_id,
                              "order_id": order_id, "provider_path": str(entry["path"]),
                              "asset_id": asset["asset_id"], "source_sha256": asset["source_sha256"],
                              "relative_path": asset["relative_path"]})
    observations = []
    for scene_id, roles in roles_by_scene.items():
        observations.append(archive.commit_observation(
            scene_id=scene_id, profile=plan["profile"], processing={"extent_mode": plan["extent_mode"]}, roles=roles))
    from .scene_index import _arrow
    pa, pq = _arrow()
    delivery_path = archive.root / "orders" / request_hash / "deliveries" / order_id / "delivery_map.parquet"
    pq.write_table(pa.Table.from_pylist(delivery_rows), delivery_path, compression="zstd")
    archive.record_order(submission_id, order, local_status="verified")
    archive.update_submission(submission_id, state="verified", order_id=order_id, reason="delivery_verified")
    return {**preview, "executed": True, "order_id": order_id, "objects": len(delivery_rows),
            "observations": len(observations), "observation_ids": observations, "budget": budget.report()}
