"""Fetch complete Basemap imagery across months directly, without Orders or TIFF files."""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request

from .core import API
from .cube import active_components, ingest_raster
from .quad_orders import _save_atomic


def completed_direct_quads(root: Path, series_id: str) -> set[tuple[str, str]]:
    active = {(row["mosaic_id"], row["quad_id"]): row["commit_key"]
              for row in active_components(root)
              if row["series_id"] == series_id and row["component"] == "image"}
    completed = set()
    for path in (root / "direct").glob("*/*/receipt.json"):
        receipt = json.loads(path.read_text(encoding="utf-8"))
        key = (receipt.get("mosaic_id"), receipt.get("quad_id"))
        if receipt.get("series_id") == series_id and receipt.get("state") == "complete" and \
                active.get(key) == receipt.get("commit_key"):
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


def fetch_quad(client, *, product: dict, root: Path, refresh: bool = False,
               max_asset_bytes: int = 512 * 1024 * 1024, chunk_size: int = 512) -> dict:
    """Download one full imagery Quad and commit its native pixels to Zarr."""
    folder = root / "direct" / product["mosaic_id"] / product["quad_id"]
    archived = _archived_image(root, product)
    if archived and not refresh:
        report = {"state": "complete", "series_id": product["series_id"],
                  "mosaic_id": product["mosaic_id"], "quad_id": product["quad_id"],
                  "month": product["month"], "commit_key": archived["commit_key"],
                  "status": "reused", "source_bytes": 0}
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
    request = Request(download, headers=headers)
    with client.opener.open(request, timeout=120) as response:
        length = response.headers.get("Content-Length")
        entry = {"path": product["mosaic_name"] + "/" + product["quad_id"] + "_quad.tif",
                 "size": int(length) if length is not None else None, "digests": {}}
        result = ingest_raster(response, root=root, product=product, component="image",
                               manifest_entry=entry, order_id="",
                               max_asset_bytes=max_asset_bytes, chunk_size=chunk_size)
    stored = _archived_image(root, product)
    if stored is None:
        raise RuntimeError("Full Quad ingest did not create an active image")
    _save_atomic(folder / "quad_metadata.json", {key: metadata.get(key)
                                                   for key in ("id", "bbox", "percent_covered")})
    report = {"state": "complete", "series_id": product["series_id"],
              "mosaic_id": product["mosaic_id"], "quad_id": product["quad_id"],
              "month": product["month"], "commit_key": stored["commit_key"],
              "status": result["status"], "source_bytes": result["source_bytes"],
              "elapsed_seconds": round(time.monotonic() - start, 3),
              "quality_status": "udm2_not_in_direct_quad_download"}
    _save_atomic(folder / "receipt.json", report)
    return report
