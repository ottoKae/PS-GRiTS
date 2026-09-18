"""Plan complete Planet Basemap quads and batch different monthly mosaics."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlencode

from .core import API, _geometry_bbox, pages, write_json

_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def _safe_id(value: str, label: str) -> str:
    if not value or not _SAFE_ID.fullmatch(value):
        raise ValueError(f"Unsafe {label}: {value!r}")
    return value


def plan_quads(client, candidate_rows: list[dict], aois: dict, series_id: str,
               *, batch_months: int = 3, max_quad_months: int = 12,
               completed_images: set[tuple[str, str]] | None = None) -> dict:
    """Read-only plan. Bbox queries are narrowed by exact polygon intersections."""
    from shapely.geometry import box, shape

    _safe_id(series_id, "series ID")
    if batch_months < 1 or max_quad_months < 1:
        raise ValueError("Batch limits must be positive")
    rows = [row for row in candidate_rows if row.get("source_kind") == "basemaps"]
    if not rows:
        raise ValueError("No Basemap candidates")
    requested: dict[tuple[str, str], dict] = {}
    memberships: list[dict] = []
    cache: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        plot_id = row["plot_id"]
        if plot_id not in aois or aois[plot_id]["aoi_id"] != row["aoi_id"]:
            raise ValueError(f"Candidate/AOI mismatch: {plot_id}")
        mosaic_id = _safe_id(str(row["source_id"]), "mosaic ID")
        mosaic_name = _safe_id(str(row["mosaic_name"]), "mosaic name")
        month = str(row["period_start"])[:7]
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise ValueError(f"Missing monthly period for {mosaic_id}")
        aoi = aois[plot_id]["geometry"]
        area = shape(aoi)
        if not area.is_valid or area.is_empty:
            raise ValueError(f"Invalid polygon for {plot_id}")
        bbox = _geometry_bbox(aoi)
        cache_key = (mosaic_id, bbox)
        if cache_key not in cache:
            url = API + f"/basemaps/v1/mosaics/{mosaic_id}/quads/?" + urlencode({"bbox": bbox})
            cache[cache_key] = [item for page in pages(client, "GET", url) for item in page.get("items", [])]
        for item in cache[cache_key]:
            quad_id = _safe_id(str(item.get("id", "")), "quad ID")
            quad_bbox = item.get("bbox")
            if not isinstance(quad_bbox, list) or len(quad_bbox) != 4:
                raise ValueError(f"Missing quad bbox for {mosaic_id}/{quad_id}")
            overlap = area.intersection(box(*quad_bbox))
            if overlap.is_empty or overlap.area <= 0:
                continue
            key = (mosaic_id, quad_id)
            product = {"series_id": series_id, "mosaic_id": mosaic_id,
                       "mosaic_name": mosaic_name, "month": month, "quad_id": quad_id,
                       "quad_bbox": quad_bbox, "percent_covered": item.get("percent_covered")}
            if key in requested and requested[key] != product:
                raise ValueError(f"Conflicting quad metadata: {key}")
            requested[key] = product
            member = {"plot_id": plot_id, "aoi_id": row["aoi_id"], "month": month,
                      "mosaic_id": mosaic_id, "quad_id": quad_id}
            if member not in memberships:
                memberships.append(member)
    products = sorted(requested.values(), key=lambda x: (x["month"], x["mosaic_id"], x["quad_id"]))
    if not products:
        raise ValueError("No complete quads intersect the selected AOIs")
    completed_images = completed_images or set()
    pending_products = [product for product in products
                        if (product["mosaic_id"], product["quad_id"]) not in completed_images]
    grouped: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for product in pending_products:
        grouped[(product["month"], product["mosaic_id"], product["mosaic_name"])].append(product["quad_id"])
    batches = []
    current = []
    current_quad_months = 0
    for (month, mosaic_id, mosaic_name), quad_ids in sorted(grouped.items()):
        quad_ids = sorted(set(quad_ids))
        if len(quad_ids) > max_quad_months:
            raise ValueError(f"One mosaic needs {len(quad_ids)} quads; increase --max-quad-months")
        if current and (len(current) >= batch_months or current_quad_months + len(quad_ids) > max_quad_months):
            batches.append(_batch(current))
            current, current_quad_months = [], 0
        current.append({"month": month, "mosaic_id": mosaic_id,
                        "mosaic_name": mosaic_name, "quad_ids": quad_ids})
        current_quad_months += len(quad_ids)
    if current:
        batches.append(_batch(current))
    return {"schema_version": 1, "series_id": series_id, "extent_kind": "full_quad",
            "products": products, "memberships": memberships, "batches": batches,
            "already_archived_quad_months": len(products) - len(pending_products)}


def _batch(products: list[dict]) -> dict:
    payload = json.dumps(products, sort_keys=True, separators=(",", ":")).encode()
    batch_id = hashlib.sha256(payload).hexdigest()[:20]
    return {"batch_id": batch_id, "products": products,
            "quad_months": sum(len(p["quad_ids"]) for p in products)}


def order_for_batch(batch: dict) -> dict:
    if not batch["products"]:
        raise ValueError("Empty batch")
    if len(batch["products"]) != 1:
        raise ValueError("Planet Orders accepts only one Basemap product per order; use quad-fetch for multi-month batches")
    return {"name": "psgrits-quad-" + batch["batch_id"], "source_type": "basemaps",
            "order_type": "partial", "products": [
                {"mosaic_name": product["mosaic_name"], "quad_ids": product["quad_ids"]}
                for product in batch["products"]]}


def load_plan(path: Path) -> dict:
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("schema_version") != 1 or plan.get("extent_kind") != "full_quad":
        raise ValueError("Expected a full-quad v1 plan")
    if not isinstance(plan.get("batches"), list):
        raise ValueError("Plan has no batch list")
    for batch in plan["batches"]:
        if _batch(batch["products"]) != batch:
            raise ValueError("Batch identity mismatch")
    return plan


def save_plan(path: Path, plan: dict) -> None:
    write_json(path, plan)


def classify_manifest_path(path: str, batch: dict) -> tuple[str, str, str] | None:
    """Return (mosaic_id, quad_id, asset_type); refuse ambiguous month mapping."""
    parts = path.replace("\\", "/").split("/")
    if len(parts) != 2 or any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"Unexpected Basemap delivery path: {path}")
    mosaic_name, filename = parts
    matches = [p for p in batch["products"] if p["mosaic_name"] == mosaic_name]
    if len(matches) != 1:
        raise ValueError(f"Ambiguous Basemap mosaic in manifest: {mosaic_name}")
    product = matches[0]
    suffixes = {".tif": "image", "_quad.tif": "image", "_udm2.tif": "udm2", "_ortho_udm2.tif": "udm2",
                "_udm.tif": "legacy_udm", "_ortho_udm.tif": "legacy_udm",
                "_sourcetrace.tif": "sourcetrace", "_provenance_raster.tif": "sourcetrace",
                "_metadata.json": "metadata", "_sourcetrace.shz": "source_vector",
                "_provenance_vector.zip": "source_vector"}
    for quad_id in product["quad_ids"]:
        for suffix, kind in sorted(suffixes.items(), key=lambda pair: -len(pair[0])):
            if filename == quad_id + suffix:
                return product["mosaic_id"], quad_id, kind
    raise ValueError(f"Unrecognized or clipped Basemap asset: {path}")
