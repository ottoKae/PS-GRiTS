"""Fetch complete Basemap imagery across months directly, without Orders or TIFF files."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from urllib.parse import urlparse

from .b0_archive import active_representations, ingest_bytes
from .core import API
from .cube import active_components, ingest_raster
from .quad_orders import _save_atomic
from .resource_guard import TransferBudget, ensure_free_space


def completed_direct_quads(root: Path, series_id: str) -> set[tuple[str, str]]:
    active = {(row["mosaic_id"], row["quad_id"]): row["commit_key"]
              for row in active_components(root)
              if row["series_id"] == series_id and row["component"] == "image"}
    b0_active = {(row["mosaic_id"], row["quad_id"]): row["representation_id"]
                 for row in active_representations(root) if row["series_id"] == series_id}
    completed = set()
    for path in (root / "direct").glob("*/*/receipt.json"):
        receipt = json.loads(path.read_text(encoding="utf-8"))
        key = (receipt.get("mosaic_id"), receipt.get("quad_id"))
        identity = receipt.get("representation_id") or receipt.get("commit_key")
        if receipt.get("series_id") == series_id and receipt.get("state") == "complete" and \
                (active.get(key) == identity or b0_active.get(key) == identity):
            completed.add(key)
    return completed


def _archived_image(root: Path, product: dict) -> dict | None:
    matches = [row for row in active_components(root)
               if row["series_id"] == product["series_id"] and
               row["mosaic_id"] == product["mosaic_id"] and
               row["quad_id"] == product["quad_id"] and row["component"] == "image"]
    if len(matches) > 1:
        raise RuntimeError("Ambiguous archived Quad image")
    if not matches:
        return None
    row = matches[0]
    if not (root / row["store_path"]).exists() or not (root / row["metadata_path"]).exists():
        raise RuntimeError("Archived Quad files are missing; run quad-verify")
    return row


def _archived_b0(root: Path, product: dict) -> dict | None:
    matches = [row for row in active_representations(root)
               if row["series_id"] == product["series_id"]
               and row["mosaic_id"] == product["mosaic_id"]
               and row["quad_id"] == product["quad_id"]]
    if len(matches) > 1:
        raise RuntimeError("Ambiguous archived B0 Quad image")
    if not matches:
        return None
    if not (root / matches[0]["store_path"]).exists():
        raise RuntimeError("Archived B0 Quad store is missing")
    return matches[0]


def _read_bounded(stream, expected_size: int | None, max_asset_bytes: int,
                  *, on_bytes=None) -> tuple[bytes, str]:
    if expected_size is not None and expected_size > max_asset_bytes:
        raise ValueError(f"Asset exceeds memory input limit: {expected_size} > {max_asset_bytes}")
    digest = hashlib.sha256()
    payload = bytearray()
    limit = expected_size if expected_size is not None else max_asset_bytes
    while len(payload) < limit and (block := stream.read(min(1 << 20, limit - len(payload)))):
        payload.extend(block)
        digest.update(block)
        if on_bytes is not None:
            on_bytes(len(payload))
    if expected_size is None and len(payload) >= max_asset_bytes:
        raise ValueError("Asset reached the limit without a trusted Content-Length")
    if expected_size is not None and len(payload) != expected_size:
        raise RuntimeError(f"Source length mismatch: {len(payload)} != {expected_size}")
    return bytes(payload), digest.hexdigest()


def fetch_quad(client, *, product: dict, root: Path, refresh: bool = False,
               max_asset_bytes: int = 512 * 1024 * 1024, chunk_size: int = 512,
               archive_format: str = "b0", min_free_gib: int = 100,
               budget: TransferBudget | None = None) -> dict:
    """Download one full imagery Quad and commit its native pixels to Zarr."""
    folder = root / "direct" / product["mosaic_id"] / product["quad_id"]
    if archive_format not in {"b0", "legacy"}:
        raise ValueError("archive_format must be b0 or legacy")
    archived = (_archived_b0(root, product) if archive_format == "b0"
                else _archived_image(root, product))
    if archived and not refresh:
        report = {"state": "complete", "series_id": product["series_id"],
                  "mosaic_id": product["mosaic_id"], "quad_id": product["quad_id"],
                  "month": product["month"],
                  ("representation_id" if archive_format == "b0" else "commit_key"):
                      archived["representation_id" if archive_format == "b0" else "commit_key"],
                  "status": "reused", "source_bytes": 0, "archive_format": archive_format}
        _save_atomic(folder / "receipt.json", report)
        return report
    start = time.monotonic()
    url = API + f"/basemaps/v1/mosaics/{product['mosaic_id']}/quads/{product['quad_id']}"
    metadata = client.json("GET", url)
    if metadata.get("id") != product["quad_id"]:
        raise ValueError("Basemaps Quad metadata ID mismatch")
    download = (metadata.get("_links") or {}).get("download")
    parsed = urlparse(download or "")
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Basemaps Quad has no HTTPS download link")
    headers = {"Authorization": "api-key " + client.api_key} if parsed.hostname == "api.planet.com" else {}
    source_key = "|".join(str(product[key]) for key in ("series_id", "mosaic_id", "quad_id", "month"))
    try:
        ensure_free_space(root, reserve_gib=min_free_gib, additional_bytes=min(max_asset_bytes, 1 << 20))
    except OSError:
        if budget is not None:
            budget.block(source_key, "disk_reserve")
        raise
    with client.open_download(download) as response:
        length = response.headers.get("Content-Length")
        expected_size = int(length) if length is not None else None
        if archive_format == "b0":
            if expected_size is not None and expected_size > max_asset_bytes:
                if budget is not None:
                    budget.block(f"{product['series_id']}|{product['mosaic_id']}|{product['quad_id']}|{product['month']}",
                                 "asset_limit")
                raise ValueError(f"Asset exceeds memory input limit: {expected_size} > {max_asset_bytes}")
            requested = expected_size or max_asset_bytes
            attempt_id = budget.reserve(source_key, requested) if budget is not None else None
            try:
                payload, source_sha = _read_bounded(
                    response, expected_size, min(max_asset_bytes, requested),
                    on_bytes=(None if attempt_id is None else lambda n: budget.record(attempt_id, n)))
                ensure_free_space(root, reserve_gib=min_free_gib, additional_bytes=len(payload))
            except Exception as exc:
                if attempt_id is not None:
                    budget.finish(attempt_id, state="failed", reason=type(exc).__name__)
                raise
            source_label = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            try:
                result = ingest_bytes(payload, source_label=source_label, root=root, product=product,
                                      expected_sha256=source_sha, shard_edge="native")
            except Exception as exc:
                if attempt_id is not None:
                    budget.finish(attempt_id, state="failed", reason=type(exc).__name__)
                raise
            if attempt_id is not None:
                budget.finish(attempt_id, state="committed")
        else:
            entry = {"path": product["mosaic_name"] + "/" + product["quad_id"] + "_quad.tif",
                     "size": expected_size, "digests": {}}
            result = ingest_raster(response, root=root, product=product, component="image",
                                   manifest_entry=entry, order_id="",
                                   max_asset_bytes=max_asset_bytes, chunk_size=chunk_size)
    stored = (_archived_b0(root, product) if archive_format == "b0"
              else _archived_image(root, product))
    if stored is None:
        raise RuntimeError("Full Quad ingest did not create an active image")
    _save_atomic(folder / "quad_metadata.json", {key: metadata.get(key)
                                                   for key in ("id", "bbox", "percent_covered")})
    report = {"state": "complete", "series_id": product["series_id"],
              "mosaic_id": product["mosaic_id"], "quad_id": product["quad_id"],
              "month": product["month"],
              ("representation_id" if archive_format == "b0" else "commit_key"):
                  stored["representation_id" if archive_format == "b0" else "commit_key"],
              "status": result["status"], "source_bytes": result["source_bytes"],
              "elapsed_seconds": round(time.monotonic() - start, 3),
              "archive_format": archive_format,
              "quality_status": "udm2_not_in_direct_quad_download"}
    _save_atomic(folder / "receipt.json", report)
    return report
