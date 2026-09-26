"""Bounded direct downloads for frozen, product-separated Basemap plans."""

from __future__ import annotations

import hashlib
import json
import os
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError

from .core import API, PlanetAPIError, _valid_file
from .cube import _digest, _store_lock
from .quad_orders import _save_atomic
from .quads import _safe_id
from .resource_guard import BudgetExceeded, TransferBudget, ensure_free_space


def _receive(response, path: Path, *, budget: TransferBudget, source_key: str,
             max_asset_bytes: int, min_free_gib: int) -> dict:
    declared = response.headers.get("Content-Length")
    expected = int(declared) if declared is not None else None
    if expected is not None and not 0 < expected <= max_asset_bytes:
        budget.block(source_key, "asset_length")
        raise ValueError("Basemap asset has an invalid length or exceeds the asset limit")
    attempt, allowance = budget.reserve_up_to(source_key, expected or max_asset_bytes)
    received, digest = 0, hashlib.sha256()
    try:
        if expected is not None and allowance < expected:
            raise BudgetExceeded("Remaining budget cannot receive this Basemap asset")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as output:
            while received < allowance:
                block_size = min(1 << 20, allowance - received)
                ensure_free_space(path.parent, reserve_gib=min_free_gib, additional_bytes=block_size)
                interrupted = None
                try:
                    block = response.read(block_size)
                except IncompleteRead as error:
                    block, interrupted = error.partial, error
                if not block:
                    if interrupted is not None:
                        raise interrupted
                    break
                if len(block) > block_size:
                    raise RuntimeError("Download stream exceeded its requested read size")
                received += len(block)
                budget.record(attempt, received)  # Account before a possibly failing disk write.
                output.write(block)
                digest.update(block)
                if interrupted is not None:
                    raise interrupted
            if not received or expected is not None and received != expected:
                raise RuntimeError("Basemap response body is incomplete")
            if expected is None and received == allowance:
                raise BudgetExceeded("Unknown-length asset reached the bounded receive limit")
            output.flush()
            os.fsync(output.fileno())
        result = {"source_bytes": received, "source_sha256": digest.hexdigest()}
        budget.finish(attempt, state="committed")
        return result
    except BaseException as error:
        budget.finish(attempt, state="failed", reason=type(error).__name__)
        raise


def fetch_basemap(client, *, product: dict, root: Path, plan_id: str,
                  budget: TransferBudget, max_asset_bytes: int,
                  min_free_gib: int, chunk_size: int = 512, refresh: bool = False) -> dict:
    """Reuse a pinned representation or download, validate and ingest one Quad.

    No Orders request is made. A new frozen plan is needed to select a different
    catalog version; use refresh for changed bytes under unchanged catalog fields.
    Repeating a plan never follows an unrelated newer revision.
    """
    from .basemap_archive import ingest_basemap, records, verify_record

    _safe_id(plan_id, "plan ID")
    for name in ("mosaic_id", "quad_id"):
        _safe_id(product[name], name)
    if max_asset_bytes < 1 or min_free_gib < 1 or not 1 <= chunk_size <= 2048:
        raise ValueError("Basemap asset/disk limits and chunk size must be positive and bounded")
    root = Path(root)
    key = _digest(product)
    source_key = _digest([plan_id, key]) if refresh else key
    binding = root / "plans" / plan_id / "bindings" / f"{key}.json"
    ready = root / "incoming" / f"{source_key}.json"
    part = root / "incoming" / f"{source_key}.tif.part"

    def cleanup(row):
        if part.exists() and _valid_file(part, {"size": row["source_bytes"],
                                               "digests": {"sha256": row["source_sha256"]}}):
            if ready.exists():
                receipt = json.loads(ready.read_text(encoding="utf-8"))
                if receipt.get("product_hash") != key or receipt.get("source_sha256") != row["source_sha256"]:
                    raise ValueError("Retained source receipt conflicts with committed Basemap")
                ready.unlink()
            part.unlink()

    with _store_lock(root / "locks" / f"source_{source_key}.lock"):
        budget.recover_source(source_key)
        existing = records(root)
        if binding.exists():
            pinned = json.loads(binding.read_text(encoding="utf-8"))
            if pinned.get("product_hash") != key or pinned.get("plan_id") != plan_id:
                raise ValueError("Basemap plan binding identity mismatch")
            matches = [row for row in existing
                       if row["representation_id"] == pinned["representation_id"]]
        else:
            matches = [] if refresh else [row for row in existing if row.get("product") == product]
        if len(matches) > 1:
            raise ValueError("Several archived source revisions match; use a pinned plan")
        if matches:
            row = matches[0]
            if row.get("product") != product:
                raise ValueError("Pinned Basemap belongs to a different product")
            verify_record(root, row)
            _save_atomic(binding, {"plan_id": plan_id, "product_hash": key,
                                   "representation_id": row["representation_id"]})
            cleanup(row)
            return {**row, "status": "reused", "received_bytes": 0}
        if binding.exists():
            raise RuntimeError("Pinned Basemap representation is missing; run basemap-verify")

        received = 0
        if ready.exists():
            receipt = json.loads(ready.read_text(encoding="utf-8"))
            if receipt.get("product_hash") != key or not _valid_file(part, {
                "size": receipt.get("source_bytes"),
                "digests": {"sha256": receipt.get("source_sha256")},
            }):
                raise RuntimeError("Retained Basemap source failed identity/checksum verification")
        else:
            url = API + f"/basemaps/v1/mosaics/{product['mosaic_id']}/quads/{product['quad_id']}"
            metadata = client.json("GET", url)
            if metadata.get("id") != product["quad_id"]:
                raise ValueError("Basemap Quad metadata ID mismatch")
            if metadata.get("quad_download") is False:
                raise PermissionError("The account cannot download this Quad")
            download = (metadata.get("_links") or {}).get("download")
            if not download:
                raise PermissionError("Basemap Quad has no accessible download link")
            try:
                with client.open_download(download) as response:
                    receipt = _receive(response, part, budget=budget, source_key=source_key,
                                       max_asset_bytes=max_asset_bytes, min_free_gib=min_free_gib)
            except (HTTPError, URLError, PlanetAPIError) as error:
                code = getattr(error, "code", getattr(error, "status_code", None))
                if isinstance(error, HTTPError):
                    error.close()
                raise RuntimeError(f"Basemap download failed; HTTP {code or 'unavailable'}") from None
            receipt["product_hash"] = key
            _save_atomic(ready, receipt)
            received = receipt["source_bytes"]

        # Account for an uncompressed image+mask estimate before constructing Zarr.
        import rasterio
        import numpy as np
        with rasterio.open(part) as source:
            estimate = source.width * source.height * sum(np.dtype(dtype).itemsize + 1
                                                          for dtype in source.dtypes)
        ensure_free_space(root, reserve_gib=min_free_gib, additional_bytes=estimate * 2)
        result = ingest_basemap(part, root=root, product=product,
                                expected_sha256=receipt["source_sha256"], chunk_size=chunk_size)
        _save_atomic(binding, {"plan_id": plan_id, "product_hash": key,
                               "representation_id": result["representation_id"]})
        # Both paths were derived beneath this archive, never from a provider filename.
        cleanup(result)
        return {**result, "received_bytes": received}
