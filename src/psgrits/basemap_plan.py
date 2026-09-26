"""Read-only, cadence-independent Basemap discovery and frozen download plans."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from .core import API, PlanetAPIError, _geometry_bbox, pages, window_bounds
from .quads import _safe_id


CADENCES = ("weekly", "biweekly", "monthly", "quarterly", "semiannual", "annual", "custom", "unknown")


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def clean_metadata(value):
    """Keep provider evidence, excluding transient/signed API links recursively."""
    if isinstance(value, dict):
        return {key: clean_metadata(item) for key, item in value.items() if key != "_links"}
    if isinstance(value, list):
        return [clean_metadata(item) for item in value]
    return value


def cadence_kind(value) -> str:
    text = " ".join(str(value or "").strip().lower().split())
    aliases = {
        "daily": ("daily", "1 day", "p1d"),
        "weekly": ("weekly", "1 week", "7 days", "p1w", "p7d"),
        "biweekly": ("biweekly", "2 weeks", "14 days", "p2w", "p14d"),
        "monthly": ("monthly", "1 mon", "1 month", "1 months", "p1m"),
        "quarterly": ("quarterly", "3 mons", "3 months", "3 mon", "p3m"),
        "semiannual": ("semiannual", "semi-annual", "6 mons", "6 months", "6 mon", "p6m"),
        "annual": ("annual", "yearly", "1 year", "12 mons", "12 months", "12 mon", "p1y", "p12m"),
    }
    return next((kind for kind, names in aliases.items() if text in names), "custom" if text else "unknown")


def product_descriptor(series: dict, mosaic: dict) -> dict:
    # Keep unrecognized product fields as evidence: future product variants must
    # split safely rather than being guessed from their names or band counts.
    variable = {"id", "name", "first_acquired", "last_acquired", "created", "updated",
                "published", "bbox", "geometry", "_permissions", "_links", "quad_download"}
    return {
        "identity_version": 1, "provider": "planet", "service": "basemaps",
        "series_id": str(series.get("id") or ""),
        # No verified product-profile registry exists yet. Mosaic scope is the
        # smallest safe boundary for unknown radiometry, including within series.
        "identity_scope": "mosaic", "scope_mosaic_id": str(mosaic["id"]),
        "series_product_metadata": {key: val for key, val in clean_metadata(series).items() if key not in variable},
        "mosaic_product_metadata": {key: val for key, val in clean_metadata(mosaic).items() if key not in variable},
    }


def _utc(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result.astimezone(timezone.utc) if result.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _time_match(mosaic, start, end, explicit):
    first, last = _utc(mosaic.get("first_acquired")), _utc(mosaic.get("last_acquired"))
    status = "source_range_known" if first and last and first <= last else "unknown_or_invalid"
    if start is None:
        return True, "no_time_filter", status
    if status != "source_range_known":
        return explicit, "explicit_mosaic_unknown_time" if explicit else "uncertain_time", status
    left, right = _utc(start), _utc(end)
    if first >= right or last < left:
        return False, "outside_time_window", status
    if last == left and first != last:
        return explicit, "explicit_mosaic_boundary" if explicit else "uncertain_end_boundary", status
    return True, "source_acquired_overlap", status


def catalog_basemaps(client, aois, windows, *, series_ids=(), mosaic_ids=(), all_mosaics=False, cadences=()):
    """Discover all accessible variants without inferring product radiometry.

    Time filters compare source acquisition ranges. Undated and ambiguous-boundary
    candidates remain visible, unselected unless explicitly requested by mosaic ID.
    No temporal filter is applied when ``windows`` is empty.
    Cadences are an OR filter on provider interval metadata, independent of dates.
    """
    from shapely.geometry import box, shape

    series_ids = sorted({_safe_id(str(value), "series ID") for value in series_ids})
    mosaic_ids = sorted({_safe_id(str(value), "mosaic ID") for value in mosaic_ids})
    if isinstance(cadences, str) or any(value not in CADENCES for value in cadences):
        raise ValueError(f"cadences must be a selection of {', '.join(CADENCES)}")
    cadence_selection = {"kinds": sorted(set(cadences)), "operator": "any", "basis": "provider_interval"}
    if not (series_ids or mosaic_ids or all_mosaics):
        raise ValueError("Choose series IDs, mosaic IDs, or all_mosaics")
    if not aois:
        raise ValueError("At least one AOI is required")
    basemap_windows = [window for window in windows if window.get("source_kind") == "basemaps"]
    if windows and not basemap_windows:
        raise ValueError("No Basemap windows")
    if not windows:
        basemap_windows = [{"plot_id": plot_id, "window_id": ""} for plot_id in sorted(aois)]
    areas = {}
    for plot_id, aoi in aois.items():
        area = shape(aoi["geometry"])
        if area.geom_type not in {"Polygon", "MultiPolygon"} or not area.is_valid or area.is_empty:
            raise ValueError(f"Invalid polygon for {plot_id}")
        areas[plot_id] = area
    requests, sources = [], {}

    def add_source(series, mosaic):
        mosaic_id = _safe_id(str(mosaic.get("id") or ""), "mosaic ID")
        key = (str(series.get("id") or ""), mosaic_id)
        source = {"series_metadata": clean_metadata(series), "mosaic_metadata": clean_metadata(mosaic)}
        if key in sources and sources[key] != source:
            raise ValueError(f"Conflicting catalog metadata for {key}")
        sources[key] = source

    for series_id in series_ids:
        url = API + f"/basemaps/v1/series/{series_id}/"
        series = client.json("GET", url)
        if str(series.get("id")) != series_id:
            raise ValueError("Series response identity mismatch")
        requests.append(url)
        url += "mosaics/"
        requests.append(url)
        for page in pages(client, "GET", url):
            for mosaic in page.get("mosaics", []):
                add_source(series, mosaic)
    if all_mosaics:
        url = API + "/basemaps/v1/mosaics/"
        requests.append(url)
        for page in pages(client, "GET", url):
            for mosaic in page.get("mosaics", []):
                add_source({}, mosaic)
    for mosaic_id in mosaic_ids:
        url = API + f"/basemaps/v1/mosaics/{mosaic_id}/"
        requests.append(url)
        mosaic = client.json("GET", url)
        if str(mosaic.get("id")) != mosaic_id:
            raise ValueError("Mosaic response identity mismatch")
        # A direct selector also grants explicit eligibility to its series rows.
        matching = [source for key, source in sources.items() if key[1] == mosaic_id]
        if any(source["mosaic_metadata"] != clean_metadata(mosaic) for source in matching):
            raise ValueError("Catalog metadata changed while resolving explicit mosaic ID")
        if not matching:
            add_source({}, mosaic)

    rows, cache, quad_errors, diagnostics = {}, {}, {}, []
    for (series_id, mosaic_id), source in sorted(sources.items()):
        series, mosaic = source["series_metadata"], source["mosaic_metadata"]
        descriptor = product_descriptor(series, mosaic)
        product_id = digest(descriptor)
        raw_interval = mosaic.get("interval") or series.get("interval") or ""
        cadence = cadence_kind(raw_interval)
        if cadence_selection["kinds"] and cadence not in cadence_selection["kinds"]:
            diagnostics.append({"series_id": series_id, "mosaic_id": mosaic_id,
                                "reason": "cadence_filtered", "cadence_kind": cadence,
                                "cadence_raw": raw_interval, "cadence_selection": cadence_selection})
            continue
        for window in basemap_windows:
            plot_id = window["plot_id"]
            if plot_id not in aois:
                raise ValueError(f"Unknown plot ID: {plot_id}")
            start, end = window_bounds(window) if window.get("start_date") else (None, None)
            if series.get("quad_download") is False or mosaic.get("quad_download") is False:
                diagnostics.append({"series_id": series_id, "mosaic_id": mosaic_id, "plot_id": plot_id,
                                    "window_id": window["window_id"], "reason": "permission_denied"})
                continue
            selected, reason, temporal_status = _time_match(mosaic, start, end, mosaic_id in mosaic_ids)
            if reason != "source_acquired_overlap":
                diagnostics.append({"series_id": series_id, "mosaic_id": mosaic_id, "plot_id": plot_id,
                                    "window_id": window["window_id"], "reason": reason,
                                    "temporal_status": temporal_status})
            if reason == "outside_time_window":
                continue
            aoi = aois[plot_id]
            bbox = _geometry_bbox(aoi["geometry"])
            key = (mosaic_id, bbox)
            if key not in cache:
                url = API + f"/basemaps/v1/mosaics/{mosaic_id}/quads/?" + urlencode({"bbox": bbox})
                requests.append(url)
                try:
                    cache[key] = [item for page in pages(client, "GET", url) for item in page.get("items", [])]
                except PlanetAPIError as exc:
                    if exc.status_code not in {403, 404}:
                        raise
                    cache[key], quad_errors[key] = [], exc.status_code
            if key in quad_errors:
                diagnostics.append({"series_id": series_id, "mosaic_id": mosaic_id, "plot_id": plot_id,
                                    "window_id": window["window_id"], "status_code": quad_errors[key],
                                    "reason": "quad_access_denied" if quad_errors[key] == 403 else "quad_not_found"})
                continue
            matched = False
            for quad in cache[key]:
                quad_id = _safe_id(str(quad.get("id") or ""), "quad ID")
                quad_bbox = quad.get("bbox")
                _validate_bbox(quad_bbox)
                overlap = areas[plot_id].intersection(box(*quad_bbox))
                if overlap.is_empty or overlap.area <= 0:
                    continue
                matched = True
                flags = (series.get("quad_download"), mosaic.get("quad_download"), quad.get("quad_download"))
                permission = "denied" if any(value is False for value in flags) else "granted" if any(value is True for value in flags) else "unknown"
                row_selected = selected and permission != "denied"
                row_reason = "permission_denied" if permission == "denied" else reason
                if permission == "denied":
                    diagnostics.append({"series_id": series_id, "mosaic_id": mosaic_id, "quad_id": quad_id,
                                        "plot_id": plot_id, "window_id": window["window_id"], "reason": row_reason})
                identity = (product_id, mosaic_id, quad_id)
                member = {"product_id": product_id, "mosaic_id": mosaic_id, "quad_id": quad_id,
                          "plot_id": plot_id, "aoi_id": aoi["aoi_id"], "window_id": window["window_id"],
                          "geometry_hash": digest(aoi["geometry"]), "geometry": aoi["geometry"],
                          "query_start_utc": start, "query_end_exclusive_utc": end,
                          "selection_time_basis": "source_acquired_overlap" if start else "none",
                          "cadence_selection": cadence_selection,
                          "selected": row_selected, "selection_reason": row_reason}
                record = {
                    "product_id": product_id, "product_descriptor": descriptor,
                    "series_id": series_id, "mosaic_id": mosaic_id, "mosaic_name": mosaic.get("name", ""),
                    "quad_id": quad_id, "quad_bbox": quad_bbox, "percent_covered": quad.get("percent_covered"),
                    "series_metadata": series, "mosaic_metadata": mosaic, "quad_metadata": clean_metadata(quad),
                    "source_first_acquired": mosaic.get("first_acquired"),
                    "source_last_acquired": mosaic.get("last_acquired"),
                    "nominal_start_utc": None, "nominal_end_exclusive_utc": None,
                    "period_evidence": "unknown", "source_endpoint_semantics": "unknown",
                    "temporal_status": temporal_status, "series_interval_raw": series.get("interval"),
                    "mosaic_interval_raw": mosaic.get("interval"), "cadence_raw": raw_interval,
                    "cadence_kind": cadence, "profile_status": "unverified_provider_metadata",
                    "download_permission": permission,
                }
                if identity not in rows:
                    rows[identity] = dict(record, memberships=[], selected=False)
                elif {key: value for key, value in rows[identity].items() if key not in {"memberships", "selected"}} != record:
                    raise ValueError(f"Conflicting quad metadata for {identity}")
                if member not in rows[identity]["memberships"]:
                    rows[identity]["memberships"].append(member)
                rows[identity]["selected"] |= row_selected
            if not matched:
                diagnostics.append({"series_id": series_id, "mosaic_id": mosaic_id, "plot_id": plot_id,
                                    "window_id": window["window_id"], "reason": "no_intersecting_quad"})
    result = [rows[key] for key in sorted(rows)]
    for row in result:
        row["catalog_selected"] = row["selected"]
    snapshot = {"schema_version": 2, "series_ids": series_ids, "mosaic_ids": mosaic_ids,
                "all_mosaics": bool(all_mosaics), "cadence_selection": cadence_selection,
                "aois": aois, "windows": windows,
                "requests": requests, "sources": list(sources.values()), "diagnostics": diagnostics,
                "candidate_count": len(result), "selected_count": sum(row["selected"] for row in result)}
    snapshot["catalog_hash"] = digest([{key: value for key, value in row.items() if key != "selected"} for row in result])
    return result, snapshot


CSV_COLUMNS = ("product_id", "series_id", "mosaic_id", "mosaic_name", "quad_id", "cadence_kind",
               "source_first_acquired", "source_last_acquired", "download_permission", "selected", "candidate_json")


def write_candidates(path: Path, rows):
    """The selected column is editable; all evidence is frozen in candidate_json."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for row in rows:
            record = {name: row.get(name) for name in CSV_COLUMNS if name != "candidate_json"}
            record["selected"] = "true" if row["selected"] else "false"
            record["candidate_json"] = json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False)
            writer.writerow(record)


def load_candidates(path: Path):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not set(CSV_COLUMNS) <= set(reader.fieldnames or []):
            raise ValueError("Expected Basemap v2 candidates CSV")
        result = []
        for record in reader:
            row = json.loads(record["candidate_json"])
            if not isinstance(row, dict) or record["selected"].lower() not in {"true", "false"}:
                raise ValueError("Invalid candidate or selected value")
            for name in CSV_COLUMNS:
                if name not in {"selected", "candidate_json"} and record[name] != str(row.get(name) or ""):
                    raise ValueError(f"Candidate display/evidence mismatch: {name}")
            row["selected"] = record["selected"].lower() == "true"
            result.append(row)
        return result


def _validate_bbox(bbox):
    if (not isinstance(bbox, list) or len(bbox) != 4 or
            any(type(value) not in {int, float} or not math.isfinite(value) for value in bbox) or
            not (-180 <= bbox[0] < bbox[2] <= 180 and -90 <= bbox[1] < bbox[3] <= 90)):
        raise ValueError("Invalid WGS84 quad bbox")


def _validate_budget(budget):
    if not isinstance(budget, dict) or set(budget) != {"budget_bytes", "max_asset_bytes", "min_free_gib"}:
        raise ValueError("Invalid plan budget")
    for name in ("budget_bytes", "max_asset_bytes"):
        if type(budget[name]) is not int or not 1 <= budget[name] <= 2 ** 63 - 1:
            raise ValueError(f"{name} must be a positive signed 64-bit integer")
    value = budget["min_free_gib"]
    if type(value) not in {int, float} or not math.isfinite(value) or value < 1:
        raise ValueError("min_free_gib must be finite and at least 1")


def make_plan(rows, *, budget_bytes, max_asset_bytes, min_free_gib, chunk_size=512, refresh_id=None):
    """Freeze source selection; resume never recomputes identity from pending work."""
    budget = dict(budget_bytes=budget_bytes, max_asset_bytes=max_asset_bytes, min_free_gib=min_free_gib)
    _validate_budget(budget)
    products, memberships = {}, {}
    for row in rows:
        if type(row.get("selected")) is not bool:
            raise ValueError("Catalog selected must be boolean")
        if not row["selected"]:
            continue
        if row.get("download_permission") == "denied":
            raise ValueError("Selected Basemap has explicitly denied quad_download permission")
        product = {key: value for key, value in row.items() if key not in {"selected", "catalog_selected", "memberships"}}
        key = (row["product_id"], row["mosaic_id"], row["quad_id"])
        if key in products and products[key] != product:
            raise ValueError("Conflicting selected products")
        products[key] = product
        overridden = not row.get("catalog_selected", any(member["selected"] for member in row["memberships"]))
        for member in row["memberships"]:
            if member["selected"] or overridden:
                frozen = dict(member, selected=True, catalog_selected=member["selected"],
                              selection_override="explicit_candidate_selection" if overridden else None)
                memberships[digest(frozen)] = frozen
    if not products:
        raise ValueError("No selected Basemap quads")
    plan = {"schema_version": 2, "archive_format": "basemap-v2", "extent_kind": "full_quad",
            "products": [products[key] for key in sorted(products)],
            "memberships": [memberships[key] for key in sorted(memberships)],
            "budget": budget, "chunk_size": chunk_size, "refresh_id": refresh_id,
            "source_policy": "freeze_first_verified_delivery_per_plan"}
    plan["source_hash"] = digest(plan["products"])
    plan["input_hash"] = digest({"products": plan["products"], "memberships": plan["memberships"]})
    plan["plan_id"] = digest(plan)
    validate_plan(plan)
    # JSON copying prevents callers changing a frozen plan through source aliases.
    return json.loads(json.dumps(plan, allow_nan=False))


def validate_plan(plan):
    if (not isinstance(plan, dict) or plan.get("schema_version") != 2 or
            plan.get("archive_format") != "basemap-v2" or plan.get("extent_kind") != "full_quad"):
        raise ValueError("Expected a full-quad basemap-v2 plan")
    if plan.get("plan_id") != digest({key: val for key, val in plan.items() if key != "plan_id"}):
        raise ValueError("Plan identity mismatch")
    if plan.get("source_policy") != "freeze_first_verified_delivery_per_plan":
        raise ValueError("Unknown source version policy")
    if plan.get("refresh_id") is not None:
        if not isinstance(plan["refresh_id"], str):
            raise ValueError("refresh_id must be a safe string or null")
        _safe_id(plan["refresh_id"], "refresh ID")
    _validate_budget(plan.get("budget"))
    if type(plan.get("chunk_size")) is not int or not 1 <= plan["chunk_size"] <= 2048:
        raise ValueError("chunk_size must be between 1 and 2048")
    products, members = plan.get("products"), plan.get("memberships")
    if not isinstance(products, list) or not products or not isinstance(members, list) or not members:
        raise ValueError("Plan requires products and memberships")
    if plan.get("source_hash") != digest(products) or plan.get("input_hash") != digest({"products": products, "memberships": members}):
        raise ValueError("Plan source/input hash mismatch")
    identities = set()
    for product in products:
        if not isinstance(product, dict):
            raise ValueError("Invalid plan product")
        for name in ("mosaic_id", "quad_id"):
            if not isinstance(product.get(name), str):
                raise ValueError(f"{name} must be a string")
            _safe_id(str(product.get(name) or ""), name)
        if not isinstance(product.get("series_id"), str):
            raise ValueError("series_id must be a string")
        if product.get("series_id"):
            _safe_id(product["series_id"], "series ID")
        descriptor = product.get("product_descriptor")
        if (not isinstance(descriptor, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(product.get("product_id", ""))) or
                product["product_id"] != digest(descriptor)):
            raise ValueError("Product identity mismatch")
        if (descriptor.get("series_id") != product.get("series_id") or
                descriptor.get("scope_mosaic_id") != product["mosaic_id"] or descriptor.get("identity_scope") != "mosaic"):
            raise ValueError("Product source identity mismatch")
        if (not isinstance(product.get("series_metadata"), dict) or not isinstance(product.get("mosaic_metadata"), dict) or
                descriptor != product_descriptor(product["series_metadata"], product["mosaic_metadata"])):
            raise ValueError("Product descriptor does not match provider evidence")
        if str(product["mosaic_metadata"].get("id")) != product["mosaic_id"]:
            raise ValueError("Mosaic metadata identity mismatch")
        if (product.get("download_permission") == "denied" or
                product["series_metadata"].get("quad_download") is False or
                product["mosaic_metadata"].get("quad_download") is False or
                product.get("quad_metadata", {}).get("quad_download") is False):
            raise ValueError("Plan contains a Basemap without quad_download permission")
        if (product.get("source_first_acquired") != product["mosaic_metadata"].get("first_acquired") or
                product.get("source_last_acquired") != product["mosaic_metadata"].get("last_acquired") or
                product.get("nominal_start_utc") is not None or product.get("nominal_end_exclusive_utc") is not None or
                product.get("profile_status") != "unverified_provider_metadata"):
            raise ValueError("Plan time/profile evidence mismatch")
        raw_interval = product["mosaic_metadata"].get("interval") or product["series_metadata"].get("interval") or ""
        if (product.get("cadence_raw") != raw_interval or product.get("cadence_kind") != cadence_kind(raw_interval) or
                product.get("series_interval_raw") != product["series_metadata"].get("interval") or
                product.get("mosaic_interval_raw") != product["mosaic_metadata"].get("interval")):
            raise ValueError("Plan cadence evidence mismatch")
        _validate_bbox(product.get("quad_bbox"))
        identity = (product["product_id"], product["mosaic_id"], product["quad_id"])
        if identity in identities:
            raise ValueError("Duplicate plan product")
        identities.add(identity)
    member_hashes = set()
    member_identities = set()
    products_by_id = {(p["product_id"], p["mosaic_id"], p["quad_id"]): p for p in products}
    for member in members:
        if not isinstance(member, dict) or (member.get("product_id"), member.get("mosaic_id"), member.get("quad_id")) not in identities:
            raise ValueError("Membership references unknown product")
        if not member.get("plot_id") or not member.get("aoi_id") or member.get("geometry_hash") != digest(member.get("geometry")):
            raise ValueError("Invalid membership geometry or IDs")
        if member.get("selected") is not True or type(member.get("catalog_selected")) is not bool:
            raise ValueError("Plan membership must explicitly record selected and catalog eligibility")
        if "cadence_selection" in member:
            selection = member["cadence_selection"]
            kinds = selection.get("kinds") if isinstance(selection, dict) else None
            if (not isinstance(kinds, list) or any(kind not in CADENCES for kind in kinds) or
                    kinds != sorted(set(kinds)) or
                    selection != {"kinds": kinds, "operator": "any", "basis": "provider_interval"}):
                raise ValueError("Invalid membership cadence selection")
            product = products_by_id[(member["product_id"], member["mosaic_id"], member["quad_id"])]
            if kinds and product["cadence_kind"] not in kinds:
                raise ValueError("Membership cadence selection excludes its product")
        if digest(member) in member_hashes:
            raise ValueError("Duplicate membership")
        member_hashes.add(digest(member))
        member_identities.add((member["product_id"], member["mosaic_id"], member["quad_id"]))
    if member_identities != identities:
        raise ValueError("Plan product has no membership")
    return plan


def load_plan(path: Path):
    try:
        plan = json.loads(Path(path).read_text(encoding="utf-8"))
        return validate_plan(plan)
    except (KeyError, TypeError, OverflowError) as exc:
        raise ValueError("Malformed Basemap plan") from exc
