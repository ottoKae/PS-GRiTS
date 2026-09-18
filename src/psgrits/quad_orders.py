"""Run reviewed full-quad batches and ingest their deliveries directly into Zarr."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import urlopen

from .core import API, PlanetAPIError, _result_file
from .cube import active_components, ingest_url
from .quads import classify_manifest_path, order_for_batch


def _save_atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".new")
    with temp.open("w", encoding="utf-8") as output:
        json.dump(value, output, ensure_ascii=False, indent=2, sort_keys=True)
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())
    temp.replace(path)


def _small_asset(url: str, entry: dict, *, limit: int = 16 * 1024 * 1024) -> bytes:
    if urlparse(url).scheme != "https":
        raise ValueError("Only HTTPS delivery links are accepted")
    if entry.get("size") is not None and int(entry["size"]) > limit:
        raise ValueError("Metadata exceeds in-memory limit")
    with urlopen(url, timeout=120) as response:
        data = response.read(limit + 1)
    if len(data) > limit or (entry.get("size") is not None and len(data) != int(entry["size"])):
        raise RuntimeError("Metadata size mismatch")
    digests = entry.get("digests") or {}
    for algorithm in ("sha256", "md5"):
        if digests.get(algorithm) and hashlib.new(algorithm, data).hexdigest().lower() != digests[algorithm].lower():
            raise RuntimeError(f"Metadata {algorithm} mismatch")
    return data


def _find_result(order: dict, path: str) -> str:
    entries = (order.get("_links") or {}).get("results") or []
    matches = [item for item in entries if item.get("name", "").replace("\\", "/").endswith("/" + path)]
    if len(matches) != 1 or not matches[0].get("location"):
        raise RuntimeError(f"Order result missing or ambiguous: {path}")
    return matches[0]["location"]


def _order_ready(client, request: dict, folder: Path, poll_seconds: int, max_wait_seconds: int,
                 acknowledge_http_400: bool = False) -> dict:
    receipt_path = folder / "receipt.json"
    order_id = None
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if receipt.get("request") != request:
            raise RuntimeError("Existing batch receipt has a different request")
        order_id = receipt.get("order_id")
        if not order_id:
            known_rejected = receipt.get("state") == "rejected" and receipt.get("http_status") == 400
            if not known_rejected and not (acknowledge_http_400 and receipt.get("state") == "submitting"):
                raise RuntimeError("Submission outcome unknown; reconcile Planet order list before retrying")
    if not order_id:
        _save_atomic(folder / "request.json", request)
        _save_atomic(receipt_path, {"request": request, "order_id": None, "state": "submitting"})
        try:
            created = client.json("POST", API + "/compute/ops/orders/v2", request)
        except PlanetAPIError as error:
            if error.status_code == 400:
                _save_atomic(receipt_path, {"request": request, "order_id": None,
                                            "state": "rejected", "http_status": 400,
                                            "error_detail": error.detail})
            raise
        order_id = created["id"]
        _save_atomic(receipt_path, {"request": request, "order_id": order_id, "state": created.get("state")})
    deadline = time.monotonic() + max_wait_seconds
    while True:
        order = client.json("GET", API + f"/compute/ops/orders/v2/{order_id}")
        state = order.get("state", "unknown")
        _save_atomic(receipt_path, {"request": request, "order_id": order_id, "state": state})
        if state in {"success", "partial"}:
            return order
        if state in {"failed", "cancelled"}:
            raise RuntimeError(f"Order {order_id} is {state}")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Order {order_id} still {state}; resume with same plan/output")
        time.sleep(poll_seconds)


def _manifest(client, order: dict, folder: Path) -> dict:
    path = folder / "manifest.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    result = _result_file(order, "manifest.json")
    entry = {"size": None, "digests": {}}
    data = _small_asset(result["location"], entry)
    manifest = json.loads(data)
    if not isinstance(manifest.get("files"), list):
        raise ValueError("Order manifest has no files array")
    _save_atomic(path, manifest)
    return manifest


def _existing_verified(root: Path, product: dict, component: str, entry: dict) -> bool:
    entries = [row for row in active_components(root) if row["series_id"] == product["series_id"]
               and row["mosaic_id"] == product["mosaic_id"] and row["quad_id"] == product["quad_id"]
               and row["component"] == component]
    if len(entries) != 1:
        return False
    row = entries[0]
    if not (root / row["store_path"]).exists():
        raise RuntimeError(f"Committed Zarr store missing: {row['store_path']}; run quad-verify")
    metadata_path = root / row["metadata_path"]
    if not metadata_path.exists():
        raise RuntimeError(f"Committed provenance missing: {row['metadata_path']}; run quad-verify")
    recorded = json.loads(metadata_path.read_text(encoding="utf-8"))
    new_digests = entry.get("digests") or {}
    old_digests = recorded.get("manifest_entry", {}).get("digests") or {}
    if new_digests.get("sha256") and new_digests["sha256"].lower() == recorded["source_sha256"].lower():
        return True
    return bool(new_digests and new_digests == old_digests and entry.get("size") == recorded.get("source_bytes"))


def completed_quad_months(root: Path, series_id: str) -> set[tuple[str, str]]:
    """Skip replanning only after a batch has processed its entire manifest."""
    completed = set()
    for path in (root / "orders").glob("*/ingest_report.json"):
        report = json.loads(path.read_text(encoding="utf-8"))
        if report.get("series_id") != series_id or report.get("missing_images"):
            continue
        for product in report.get("completed_quad_months", []):
            completed.add((product["mosaic_id"], product["quad_id"]))
    archived = {(row["mosaic_id"], row["quad_id"])
                for row in active_components(root)
                if row["series_id"] == series_id and row["component"] == "image"}
    return completed & archived


def run_batch(client, *, batch: dict, series_id: str, root: Path,
              poll_seconds: int = 15, max_wait_seconds: int = 3600,
              max_asset_bytes: int = 512 * 1024 * 1024, chunk_size: int = 512,
              acknowledge_http_400: bool = False) -> dict:
    request = order_for_batch(batch)
    folder = root / "orders" / batch["batch_id"]
    start = time.monotonic()
    order = _order_ready(client, request, folder, poll_seconds, max_wait_seconds,
                         acknowledge_http_400=acknowledge_http_400)
    order_ready_seconds = time.monotonic() - start
    manifest = _manifest(client, order, folder)
    if any(str(entry.get("path", "")).lower().endswith((".msk", ".aux.xml")) for entry in manifest["files"]):
        raise ValueError("External raster mask/auxiliary sidecar requires explicit in-memory association")
    products = {(p["mosaic_id"], quad):
                {"series_id": series_id, "mosaic_id": p["mosaic_id"],
                 "mosaic_name": p["mosaic_name"], "quad_id": quad, "month": p["month"]}
                for p in batch["products"] for quad in p["quad_ids"]}
    seen = set()
    counts = {"committed": 0, "reused": 0, "reactivated": 0, "metadata": 0}
    received_bytes = 0
    for entry in manifest["files"]:
        path = entry.get("path", "")
        mosaic_id, quad_id, kind = classify_manifest_path(path, batch)
        key = (mosaic_id, quad_id, kind)
        if key in seen:
            raise ValueError(f"Duplicate manifest asset: {key}")
        seen.add(key)
        product = products[(mosaic_id, quad_id)]
        if kind in {"image", "udm2", "legacy_udm", "sourcetrace"}:
            if _existing_verified(root, product, kind, entry):
                counts["reused"] += 1
                continue
            location = _find_result(order, path)
            try:
                result = ingest_url(location, root=root, product=product, component=kind,
                                    manifest_entry=entry, order_id=order["id"],
                                    max_asset_bytes=max_asset_bytes, chunk_size=chunk_size)
            except HTTPError as error:
                if error.code not in {401, 403}:
                    raise
                order = client.json("GET", API + f"/compute/ops/orders/v2/{order['id']}")
                location = _find_result(order, path)
                result = ingest_url(location, root=root, product=product, component=kind,
                                    manifest_entry=entry, order_id=order["id"],
                                    max_asset_bytes=max_asset_bytes, chunk_size=chunk_size)
            counts[result["status"]] += 1
            received_bytes += result.get("source_bytes", 0)
        else:
            target = root / "provenance" / series_id / mosaic_id / quad_id / Path(path).name
            digests = entry.get("digests") or {}
            existing = target.read_bytes() if target.exists() else None
            valid_existing = (existing is not None and
                              (entry.get("size") is None or len(existing) == int(entry["size"])) and
                              all(hashlib.new(algorithm, existing).hexdigest().lower() == digests[algorithm].lower()
                                  for algorithm in ("sha256", "md5") if digests.get(algorithm)))
            if not valid_existing:
                data = _small_asset(_find_result(order, path), entry)
                received_bytes += len(data)
                target.parent.mkdir(parents=True, exist_ok=True)
                temp = target.with_name(target.name + ".new")
                temp.write_bytes(data)
                temp.replace(target)
            counts["metadata"] += 1
    missing_images = [f"{mosaic}/{quad}" for mosaic, quad in products if (mosaic, quad, "image") not in seen]
    missing_quality = [f"{mosaic}/{quad}" for mosaic, quad in products if (mosaic, quad, "udm2") not in seen]
    report = {"order_id": order["id"], "provider_state": order.get("state"),
              "series_id": series_id,
              "batch_id": batch["batch_id"], "counts": counts,
              "completed_quad_months": [{"mosaic_id": mosaic, "quad_id": quad}
                                        for mosaic, quad in sorted(products)
                                        if (mosaic, quad, "image") in seen],
              "received_bytes": received_bytes, "order_ready_seconds": round(order_ready_seconds, 3),
              "total_seconds": round(time.monotonic() - start, 3),
              "missing_images": missing_images, "missing_udm2": missing_quality,
              "legacy_udm": [f"{mosaic}/{quad}" for mosaic, quad in products
                             if (mosaic, quad, "legacy_udm") in seen]}
    _save_atomic(folder / "ingest_report.json", report)
    if missing_images:
        raise RuntimeError(f"Order {order['id']} lacked {len(missing_images)} requested quad images")
    return report
