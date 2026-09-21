"""Retain the exact delivered COG bytes, independently of the pixel Zarr archive."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from datetime import datetime, timezone
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request

from .core import API, PlanetAPIError, _valid_file
from .cube import _source_header, _store_lock
from .quad_orders import _save_atomic
from .quads import _safe_id


def _header(path: Path) -> dict:
    import rasterio

    with rasterio.open(path) as source:
        layout = source.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")
        if source.driver != "GTiff" or not source.is_tiled or not source.crs:
            raise ValueError("Downloaded asset is not a tiled georeferenced GeoTIFF")
        header = _source_header(source)
        # Older Planet COGs lack GDAL's optional LAYOUT marker. Do not rewrite them.
        header.update(block_shapes=[list(shape) for shape in source.block_shapes],
                      overviews={str(i): source.overviews(i) for i in source.indexes},
                      compression=source.compression.name if source.compression else None,
                      layout_marker=layout, validation="raster_header_only")
        return header


def fetch_cog(client, *, product: dict, root: Path, refresh: bool = False,
              max_asset_bytes: int = 512 * 1024 * 1024, min_free_gib: int = 1) -> dict:
    """Stream original bytes to an atomic TIFF; resume only after checksum validation.

    A new output root is required to fetch a newer provider revision. No existing
    original is silently replaced. Completed local files are not freshness checks.
    """
    if max_asset_bytes < 1 or min_free_gib < 1:
        raise ValueError("Asset byte limit and free-space reserve must be positive")
    reserve = min_free_gib * 1024 ** 3
    if refresh:
        raise ValueError("COG refresh requires a new output root; existing originals are never replaced")
    identity = {key: _safe_id(str(product[key]), key)
                for key in ("series_id", "mosaic_id", "quad_id")}
    month = str(product["month"])
    if datetime.strptime(month, "%Y-%m").strftime("%Y-%m") != month:
        raise ValueError("Expected a YYYY-MM product month")
    folder = root / "cog" / identity["series_id"] / identity["mosaic_id"]
    target = folder / (identity["quad_id"] + ".tif")
    part = target.with_suffix(".tif.part")
    receipt_path = folder / (identity["quad_id"] + ".json")
    with _store_lock(folder / (identity["quad_id"] + ".lock")):
        if receipt_path.exists():
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            if any(receipt.get(k) != v for k, v in identity.items()) or receipt.get("month") != month:
                raise ValueError("COG receipt/product identity mismatch")
            if receipt.get("state") in {"ready", "complete"}:
                existing = target if target.exists() else part
                entry = {"size": receipt["source_bytes"], "digests": {"sha256": receipt["sha256"]}}
                if not _valid_file(existing, entry):
                    raise RuntimeError("Existing COG failed SHA-256/length verification; original retained")
                if not target.exists():
                    os.replace(part, target)
                if receipt["state"] != "complete":
                    receipt["state"] = "complete"
                    _save_atomic(receipt_path, receipt)
                return {**receipt, "status": "reused", "source_bytes": 0}
            raise RuntimeError("Unrecognized COG receipt state; existing files retained")
        if target.exists():
            raise RuntimeError("COG exists without a valid receipt; original retained")
        start = time.monotonic()
        url = API + f"/basemaps/v1/mosaics/{identity['mosaic_id']}/quads/{identity['quad_id']}"
        for attempt in range(1, 4):
            try:
                metadata = client.json("GET", url)
                if metadata.get("id") != identity["quad_id"]:
                    raise ValueError("Basemaps Quad metadata ID mismatch")
                download = (metadata.get("_links") or {}).get("download")
                parsed = urlparse(download or "")
                if parsed.scheme != "https" or not parsed.hostname:
                    raise ValueError("Basemaps Quad has no HTTPS download link")
                headers = {"Authorization": "api-key " + client.api_key} if parsed.hostname == "api.planet.com" else {}
                with client.opener.open(Request(download, headers=headers), timeout=120) as response:
                    declared = response.headers.get("Content-Length")
                    expected = int(declared) if declared is not None else None
                    if expected is not None and not 0 < expected <= max_asset_bytes:
                        raise ValueError("COG response exceeds asset limit or has an invalid length")
                    if shutil.disk_usage(folder).free < (expected or max_asset_bytes) + reserve:
                        raise OSError(f"Insufficient disk space for COG plus {min_free_gib} GiB reserve")
                    digest, size = hashlib.sha256(), 0
                    with part.open("wb") as output:
                        while chunk := response.read(1024 * 1024):
                            size += len(chunk)
                            if size > max_asset_bytes or (expected is not None and size > expected):
                                raise ValueError("COG transfer exceeds its declared length or asset limit")
                            if shutil.disk_usage(folder).free < len(chunk) + reserve:
                                raise OSError(f"COG transfer stopped to preserve {min_free_gib} GiB free disk space")
                            output.write(chunk)
                            digest.update(chunk)
                        output.flush()
                        os.fsync(output.fileno())
                    if not size or (expected is not None and size != expected):
                        raise IncompleteRead(b"")
                    http_headers = {key: response.headers.get(key) for key in
                                    ("Content-Length", "Content-Type", "ETag", "Last-Modified")
                                    if response.headers.get(key) is not None}
                if not _valid_file(part, {"size": size, "digests": {"sha256": digest.hexdigest()}}):
                    raise RuntimeError("COG disk readback failed SHA-256/length verification")
                header = _header(part)
                receipt = {**identity, "month": month, "mosaic_name": product.get("mosaic_name", ""),
                           "state": "ready", "status": "downloaded", "format": "original_cog",
                           "path": target.relative_to(root).as_posix(), "source_bytes": size,
                           "sha256": digest.hexdigest(), "http_headers": http_headers,
                           "quad_metadata": {key: metadata.get(key) for key in
                                             ("id", "bbox", "percent_covered")},
                           "raster_header": header, "attempts": attempt,
                           "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                           "elapsed_seconds": round(time.monotonic() - start, 3),
                           "quality_status": "udm2_not_in_direct_quad_download"}
                _save_atomic(receipt_path, receipt)
                os.replace(part, target)
                receipt["state"] = "complete"
                _save_atomic(receipt_path, receipt)
                return receipt
            except (HTTPError, PlanetAPIError, URLError, TimeoutError, ConnectionError, IncompleteRead) as error:
                # Do not expose signed download URLs in urllib's exception messages.
                code = error.code if isinstance(error, HTTPError) else getattr(error, "status_code", None)
                if isinstance(error, HTTPError):
                    error.close()
                if attempt == 3 or (code is not None and code not in {401, 403, 429, 500, 502, 503, 504}):
                    raise RuntimeError(f"COG transfer failed after {attempt} attempt(s); HTTP {code or 'unavailable'}") from None
                time.sleep(2 ** attempt)
            finally:
                # Once a ready receipt exists, retain its part for crash recovery.
                if not receipt_path.exists():
                    part.unlink(missing_ok=True)
    raise RuntimeError("COG transfer did not complete")
