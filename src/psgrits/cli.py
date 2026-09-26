"""Command line entry points for a finite PlanetScope validation batch."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Lock

from .core import (
    API, PlanetClient, catalog, fulfill, load_aois, load_windows, order_request,
    pages, read_csv, request_hash, selected_candidates, write_csv, write_json,
)


def _client(*, before_request=None) -> PlanetClient:
    return PlanetClient(os.environ.get("PL_API_KEY", ""), before_request=before_request)


class _RequestPacer:
    """Share a conservative two API requests/second budget across workers."""

    def __init__(self):
        self.lock = Lock()
        self.next_request = 0.0

    def __call__(self):
        with self.lock:
            delay = self.next_request - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.next_request = time.monotonic() + 0.5


def _series(args) -> int:
    series = []
    for page in pages(_client(), "GET", API + "/basemaps/v1/series/"):
        for item in page.get("series", []):
            series.append({key: item.get(key) for key in ("id", "name", "interval", "first_acquired", "last_acquired")})
    print(json.dumps(series, ensure_ascii=False, indent=2))
    return 0


def _catalog(args) -> int:
    aois = load_aois(args.aois)
    windows = load_windows(args.windows, aois)
    if not windows:
        raise ValueError("time_windows.csv has no windows")
    rows, searches = catalog(_client(), aois, windows, args.series_id)
    if args.select_all:
        for row in rows:
            row["selected"] = "true"
            row["selection_reason"] = "selected_all_catalog_matches"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    salt = hashlib.sha256(json.dumps([{"window": item["window"], "request": item["request"]} for item in searches], sort_keys=True).encode()).hexdigest()[:8]
    search_dir = args.output / "searches" / f"{stamp}_{salt}"
    if search_dir.exists():
        raise FileExistsError(f"Search snapshot already exists: {search_dir}")
    write_csv(search_dir / "candidates.csv", rows)
    monthly_coverage = []
    for window in windows:
        if window["source_kind"] != "basemaps":
            continue
        current = date.fromisoformat(window["start_date"]).replace(day=1)
        end = date.fromisoformat(window["end_date"])
        while current <= end:
            next_month = date(current.year + (current.month == 12), 1 if current.month == 12 else current.month + 1, 1)
            month = current.strftime("%Y-%m")
            matches = [row for row in rows if row["source_kind"] == "basemaps" and
                       row["plot_id"] == window["plot_id"] and
                       window["window_id"] in row["window_ids"].split(";") and
                       row["period_start"][:7] == month]
            listed = [mosaic for search in searches if search["window"]["window_id"] == window["window_id"]
                      for page in search["pages"] for mosaic in page.get("mosaics", [])
                      if (mosaic.get("first_acquired") or "")[:7] == month]
            monthly_coverage.append({"window_id": window["window_id"], "plot_id": window["plot_id"],
                                     "month": month, "listed_mosaic_count": len(listed), "mosaic_count": len(matches),
                                     "mosaic_names": ";".join(row["mosaic_name"] for row in matches),
                                     "status": "found" if matches else "listed_no_accessible_quad" if listed else "no_mosaic_listed"})
            current = next_month
    if monthly_coverage:
        write_csv(search_dir / "month_coverage.csv", monthly_coverage,
                  ("window_id", "plot_id", "month", "listed_mosaic_count", "mosaic_count", "mosaic_names", "status"))
    write_json(search_dir / "query.json", {"series_id": args.series_id, "searches": [{"window": item["window"], "request": item["request"]} for item in searches]})
    write_json(search_dir / "results.json", [{"window_id": item["window"]["window_id"], "pages": item["pages"]} for item in searches])
    write_json(search_dir / "aois.geojson", {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"plot_id": key, "aoi_id": value["aoi_id"]}, "geometry": value["geometry"]}
        for key, value in aois.items()
    ]})
    print(f"{len(rows)} candidates. Edit selected=true in {search_dir / 'candidates.csv'}")
    if monthly_coverage:
        print(f"Monthly coverage: {search_dir / 'month_coverage.csv'}")
    print("No image order was submitted.")
    return 0


def _download(args) -> int:
    rows = selected_candidates(args.candidates)
    if not rows:
        raise ValueError("No selected=true candidates")
    if len(rows) > args.max_orders:
        raise ValueError(f"{len(rows)} selected products exceeds --max-orders={args.max_orders}")
    aois = load_aois(args.aois)
    operations = {}
    for row in rows:
        plot_id = row["plot_id"]
        if plot_id not in aois or row["aoi_id"] != aois[plot_id]["aoi_id"]:
            raise ValueError(f"Candidate/AOI mismatch for {plot_id}")
        if row["download_permission"] == "no":
            raise ValueError(f"Candidate {row['candidate_id']} has no download permission")
        request = order_request(row, aois[plot_id]["geometry"], args.bundle)
        operations[request_hash(request)] = (row, request)
    print(f"Selected {len(rows)} candidate rows, {len(operations)} distinct clipped orders:")
    for fingerprint, (row, _) in operations.items():
        print(f"  {fingerprint}  {row['plot_id']}  {row['source_kind']}  {row['source_id']}")
    if not args.execute:
        print("Preview only. Add --execute to submit orders and download deliveries.")
        return 0
    client = _client()  # Validate credentials before scheduling any orders.
    args.output.mkdir(parents=True, exist_ok=True)
    pacer = _RequestPacer()

    def deliver(row, request):
        # Each worker owns its HTTP opener; only API pacing is shared.
        worker_client = client if args.workers == 1 else _client(before_request=pacer)
        if row["source_kind"] == "scenes":
            item_id = row["source_id"]
            if not all(c.isalnum() or c in "_-" for c in item_id):
                raise ValueError("Unsafe scene ID")
            assets = worker_client.json("GET", API + f"/data/v1/item-types/PSScene/items/{item_id}/assets")
            required = {"ortho_udm2", "ortho_analytic_4b_sr" if args.bundle == "analytic_sr_udm2" else "ortho_analytic_8b_sr"}
            if not required <= set(assets):
                raise ValueError(f"Scene {item_id} is missing {', '.join(sorted(required - set(assets)))}")
        return fulfill(worker_client, request, args.output, args.poll_seconds, args.max_wait_seconds)

    if args.workers == 1:
        for row, request in operations.values():
            print(f"Verified {deliver(row, request)}", flush=True)
        return 0

    print(f"Processing up to {args.workers} orders concurrently.", flush=True)
    failures = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        pending = {pool.submit(deliver, row, request): fingerprint
                   for fingerprint, (row, request) in operations.items()}
        for future in as_completed(pending):
            try:
                print(f"Verified {future.result()}", flush=True)
            except (ValueError, RuntimeError, TimeoutError, OSError) as exc:
                failures += 1
                print(f"Failed {pending[future]}: {exc}", file=sys.stderr, flush=True)
    if failures:
        raise RuntimeError(f"{failures} order(s) failed; completed deliveries are retained. "
                           "Resolve the reported errors before resuming with the same output directory.")
    return 0


def _basemap(args) -> int:
    """Cadence-independent commands; the existing monthly commands stay unchanged."""
    from .basemap_plan import catalog_basemaps, load_candidates, load_plan, make_plan, write_candidates

    if args.command == "basemap-catalog":
        aois = load_aois(args.aois)
        windows = load_windows(args.windows, aois) if args.windows else []
        rows, snapshot = catalog_basemaps(_client(), aois, windows, series_ids=args.series_id,
                                         mosaic_ids=args.mosaic_id, all_mosaics=args.all_mosaics,
                                         cadences=args.cadence)
        if not args.select_all:
            for row in rows:
                row["selected"] = False
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        folder = args.output / "searches" / stamp
        write_candidates(folder / "candidates.csv", rows)
        write_json(folder / "catalog.json", snapshot)
        print(json.dumps({"candidates": str(folder / "candidates.csv"), "catalog": str(folder / "catalog.json"),
                          "count": len(rows), "selected": sum(row["selected"] for row in rows),
                          "note": "Discovery only; source acquisition times, no inferred nominal periods."}, indent=2))
        return 0
    if args.command == "basemap-plan":
        if not 0 < args.budget_gib * 1024 ** 3 <= 2 ** 63 - 1:
            raise ValueError("--budget-gib must be finite, positive and fit the receive ledger")
        plan = make_plan(load_candidates(args.candidates), budget_bytes=int(args.budget_gib * 1024 ** 3),
                         max_asset_bytes=args.max_asset_mib * 1024 ** 2,
                         min_free_gib=args.min_free_gib, chunk_size=args.chunk_size,
                         refresh_id=uuid.uuid4().hex if args.refresh else None)
        path = args.output / "plans" / plan["plan_id"] / "plan.json"
        if path.exists() and load_plan(path) != plan:
            raise ValueError("Existing frozen Basemap plan differs")
        write_json(path, plan)
        print(json.dumps({"plan": str(path), "plan_id": plan["plan_id"],
                          "quad_assets": len(plan["products"]), "budget": plan["budget"]}, indent=2))
        return 0

    from .basemap_archive import publish_index, records, verify_archive
    if args.command == "basemap-fetch":
        from .basemap_download import fetch_basemap
        from .resource_guard import TransferBudget

        plan = load_plan(args.plan)
        if args.max_items < 1:
            raise ValueError("--max-items must be positive")
        products = plan["products"][:args.max_items]
        print(json.dumps({"plan_id": plan["plan_id"], "selected_prefix": len(products),
                          "plan_total": len(plan["products"]), "budget": plan["budget"],
                          "execute": args.execute, "sources": [
                              {key: product[key] for key in ("product_id", "mosaic_id", "quad_id")}
                              for product in products]}, indent=2))
        if not args.execute:
            return 0
        client = _client()
        # Check archive compatibility before any imagery transfer or budget mutation.
        records(args.output)
        stored_plan = args.output / "plans" / plan["plan_id"] / "plan.json"
        if stored_plan.exists() and load_plan(stored_plan) != plan:
            raise ValueError("Existing frozen Basemap plan differs")
        write_json(stored_plan, plan)
        limits = plan["budget"]
        budget = TransferBudget(args.output, canary_id=plan["plan_id"], budget_bytes=limits["budget_bytes"])
        try:
            # ponytail: sequential ingestion; add workers only after measured transfer bottlenecks.
            for product in products:
                result = fetch_basemap(client, product=product, root=args.output, plan_id=plan["plan_id"],
                                       budget=budget, max_asset_bytes=limits["max_asset_bytes"],
                                       min_free_gib=limits["min_free_gib"], chunk_size=plan["chunk_size"],
                                       refresh=plan.get("refresh_id") is not None)
                print(json.dumps({key: result[key] for key in
                                  ("representation_id", "store_path", "status", "received_bytes")}))
        finally:
            budget.write_report(args.output / "qa" / f"budget_{plan['plan_id']}.json")
            if records(args.output):
                print(f"Parquet: {publish_index(args.output)}")
        return 0
    if args.command == "basemap-index":
        print(publish_index(args.output))
        return 0
    if args.command == "basemap-verify":
        result = verify_archive(args.output)
        report = {"records": result, "verified": sum(row["status"] == "verified" for row in result),
                  "corrupt": sum(row["status"] == "corrupt" for row in result)}
        write_json(args.report, report)
        print(json.dumps({key: report[key] for key in ("verified", "corrupt")}, indent=2))
        return int(report["corrupt"] > 0)
    entries = records(args.output)
    print(json.dumps({"observations": len(entries), "product_partitions": len({r["product_id"] for r in entries}),
                      "entries": [{key: row[key] for key in ("product_id", "mosaic_id", "quad_id",
                                                            "representation_id", "grid_id", "store_path")}
                                  for row in entries]}, indent=2))
    return 0


def _cube_arguments(parser, *, required: bool) -> None:
    targets = parser.add_mutually_exclusive_group(required=required)
    targets.add_argument("--utm-epsg", type=int, help="Fixed regional EPSG:326xx/327xx analysis grid")
    targets.add_argument("--grid", type=Path, help="Experimental explicit geobox JSON")
    targets.add_argument("--basemap-root", type=Path, help="Exact verified Basemap comparison grid")
    parser.add_argument("--basemap-representation-id")
    parser.add_argument("--resolution", type=float, default=3)
    parser.add_argument("--tile-size", type=int, default=2048)
    parser.add_argument("--chunk-size", type=int, default=512)
    parser.add_argument("--budget-gib", type=float, required=required,
                        help="Derived Zarr byte budget; separate from the frozen TIFF transfer budget")
    parser.add_argument("--max-slices", type=int, default=10000)
    parser.add_argument("--min-free-gib", type=float, default=1)


def _cube_options(args) -> dict:
    if args.budget_gib is None or not math.isfinite(args.budget_gib * 2**30) or args.budget_gib <= 0:
        raise ValueError("Cube output requires a finite positive --budget-gib")
    if args.grid:
        grid = json.loads(args.grid.read_text(encoding="utf-8"))
    elif args.utm_epsg:
        grid = {"kind": "utm", "crs": f"EPSG:{args.utm_epsg}", "resolution": args.resolution,
                "tile_size": args.tile_size, "origin": [0, 0]}
    elif args.basemap_root:
        grid = None
    else:
        raise ValueError("Cube output requires --utm-epsg, --grid or --basemap-root")
    return {"grid_spec": grid, "basemap_root": args.basemap_root,
            "basemap_representation_id": args.basemap_representation_id,
            "chunk_size": args.chunk_size, "max_output_bytes": int(args.budget_gib * 2**30),
            "max_slices": args.max_slices, "min_free_gib": args.min_free_gib}


def _scene_cube(args) -> int:
    from . import scene_cube
    if args.command == "scene-cube-plan":
        from .scene_cube_plan import build_cube_plan
        plan, path = build_cube_plan(source_root=args.source_root, root=args.output,
                                     source_plan_id=args.source_plan_id, snapshot=args.snapshot,
                                     **_cube_options(args))
        result = {"plan": str(path), "plan_id": plan["plan_id"], "sources": len(plan["sources"]),
                  "grids": len(plan["grids"]), "slices": len(plan["slices"]),
                  "budget": plan["budget"], "orders_submitted": 0}
    elif args.command == "scene-cube-build":
        from .scene_cube_plan import validate_cube_plan
        if args.max_slices is not None and args.max_slices < 1:
            raise ValueError("--max-slices must be positive")
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        validate_cube_plan(plan)
        result = (scene_cube.ingest_plan(plan, source_root=args.source_root, root=args.output,
                                         max_slices=args.max_slices) if args.execute else
                  {"plan_id": plan["plan_id"], "execute": False,
                   "slices": len(plan["slices"][:args.max_slices]), "budget": plan["budget"], "orders_submitted": 0})
    elif args.command == "scene-cube-status":
        result = {"slices": scene_cube.records(args.output)}
    elif args.command == "scene-cube-index":
        result = {"snapshot": str(scene_cube.publish_index(args.output))}
    elif args.command == "scene-cube-verify":
        result = scene_cube.verify_archive(args.output)
        write_json(args.report, result)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["accepted"] else 1
    else:
        from .scene_cube_reader import CubeReader
        reader = CubeReader(args.output, snapshot=args.snapshot)
        result = reader.read_points(cube_product_id=args.product_id, target_grid_id=args.grid_id,
                                    start=args.start, end=args.end, points=[(args.x, args.y)],
                                    point_crs=args.point_crs, bands=args.bands,
                                    quality_policy=args.quality_policy)
        result = {"values": result["values"].tolist(),
                  "valid": (~result["values"].mask).tolist(),
                  "observation_ids": result["observation_ids"],
                  "acquired_utc": [str(value) for value in result["acquired_utc"]], "unit_mode": "dn"}
        # MaskedArray.tolist encodes masked samples as portable JSON null.
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="psgrits", description="PlanetScope plot catalog and native Quad archive")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("series", help="List accessible Basemap series without ordering imagery")
    basemap_catalog = sub.add_parser("basemap-catalog", help="Discover any accessible Basemap Mosaic/Quad product")
    basemap_catalog.add_argument("--aois", type=Path, required=True)
    basemap_catalog.add_argument("--windows", type=Path, help="Optional acquisition-date windows; omit for all dates")
    basemap_catalog.add_argument("--series-id", action="append", default=[], help="Repeat for multiple series")
    basemap_catalog.add_argument("--mosaic-id", action="append", default=[], help="Explicit standalone or series Mosaic")
    basemap_catalog.add_argument("--all-mosaics", action="store_true", help="Enumerate the accessible Mosaic catalog")
    from .basemap_plan import CADENCES
    basemap_catalog.add_argument("--cadence", action="append", choices=CADENCES, default=[],
                                 help="Repeat to include any selected provider cadence; default includes all cadences")
    basemap_catalog.add_argument("--select-all", action="store_true", help="Select eligible candidates; does not download")
    basemap_catalog.add_argument("--output", type=Path, required=True)
    basemap_plan = sub.add_parser("basemap-plan", help="Freeze product-isolated Basemap sources and receive limits")
    basemap_plan.add_argument("--candidates", type=Path, required=True)
    basemap_plan.add_argument("--output", type=Path, required=True)
    basemap_plan.add_argument("--budget-gib", type=float, required=True)
    basemap_plan.add_argument("--max-asset-mib", type=int, default=2048)
    basemap_plan.add_argument("--min-free-gib", type=int, default=100)
    basemap_plan.add_argument("--chunk-size", type=int, default=512)
    basemap_plan.add_argument("--refresh", action="store_true", help="Freeze a new source refresh; preserve earlier revisions")
    basemap_fetch = sub.add_parser("basemap-fetch", help="Preview/download a fixed prefix into independent native Zarrs")
    basemap_fetch.add_argument("--plan", type=Path, required=True)
    basemap_fetch.add_argument("--output", type=Path, required=True)
    basemap_fetch.add_argument("--max-items", type=int, default=16, help="First N frozen plan entries, including completed ones")
    basemap_fetch.add_argument("--execute", action="store_true")
    for name, help_text in (("basemap-status", "List immutable native Basemap observations"),
                            ("basemap-index", "Publish a native Basemap Parquet snapshot"),
                            ("basemap-verify", "Verify all native Basemap pixels, masks and identities")):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--output", type=Path, required=True)
        if name == "basemap-verify":
            command.add_argument("--report", type=Path, required=True)
    lookup = sub.add_parser("catalog", help="Search dates/AOIs and write candidates.csv without ordering imagery")
    lookup.add_argument("--aois", type=Path, required=True, help="WGS84 download AOI GeoJSON FeatureCollection")
    lookup.add_argument("--windows", type=Path, required=True, help="Time windows CSV")
    lookup.add_argument("--series-id", help="Accessible monthly Basemap series ID")
    lookup.add_argument("--select-all", action="store_true", help="Preselect every catalog match; no order is created")
    lookup.add_argument("--output", type=Path, required=True, help="Data root")
    delivery = sub.add_parser("download", help="Preview or fetch selected candidate IDs")
    delivery.add_argument("--candidates", type=Path, required=True)
    delivery.add_argument("--aois", type=Path, required=True)
    delivery.add_argument("--output", type=Path, required=True)
    delivery.add_argument("--bundle", choices=("analytic_sr_udm2", "analytic_8b_sr_udm2"), default="analytic_sr_udm2")
    delivery.add_argument("--max-orders", type=int, default=20)
    delivery.add_argument("--workers", type=int, choices=range(1, 9), default=1,
                          help="Concurrent orders (1-8; default 1). Start with 3; plan limits still apply.")
    delivery.add_argument("--poll-seconds", type=int, default=15)
    delivery.add_argument("--max-wait-seconds", type=int, default=3600)
    delivery.add_argument("--execute", action="store_true", help="Actually submit the selected orders")
    scene_plan = sub.add_parser("scene-plan", help="Freeze a deduplicated PSScene plan without ordering")
    scene_plan.add_argument("--candidates", type=Path, required=True)
    scene_plan.add_argument("--windows", type=Path, required=True)
    scene_plan.add_argument("--aois", type=Path, required=True)
    scene_plan.add_argument("--output", type=Path, required=True)
    scene_plan.add_argument("--profile", choices=("sr8", "sr4", "visual"), default="sr8")
    scene_plan.add_argument("--extent-mode", choices=("full_scene",), default="full_scene")
    scene_plan.add_argument("--budget-gib", type=float, required=True,
                            help="Persistent response-body budget for this frozen plan")
    scene_plan.add_argument("--max-asset-mib", type=int, default=4096)
    scene_plan.add_argument("--min-free-gib", type=int, default=100)
    scene_fetch = sub.add_parser("scene-fetch", help="Preview or execute one frozen PSScene batch")
    scene_fetch.add_argument("--plan", type=Path, required=True)
    scene_fetch.add_argument("--output", type=Path, required=True)
    scene_fetch.add_argument("--max-items", type=int, default=16)
    scene_fetch.add_argument("--poll-seconds", type=int, default=15)
    scene_fetch.add_argument("--max-wait-seconds", type=int, default=3600)
    scene_fetch.add_argument("--execute", action="store_true")
    scene_fetch.add_argument("--cube-output", type=Path,
                             help="Also build each verified TIFF batch into a separate recoverable cube archive")
    _cube_arguments(scene_fetch, required=False)
    scene_status = sub.add_parser("scene-status", help="Show plan-scoped PSScene completion")
    scene_status.add_argument("--plan-id", required=True)
    scene_status.add_argument("--output", type=Path, required=True)
    scene_index = sub.add_parser("scene-index", help="Publish an archive-wide PSScene Parquet snapshot")
    scene_index.add_argument("--output", type=Path, required=True)
    scene_verify = sub.add_parser("scene-verify", help="Verify one PSScene plan and its immutable files")
    scene_verify.add_argument("--plan-id", required=True)
    scene_verify.add_argument("--output", type=Path, required=True)
    scene_verify.add_argument("--snapshot")
    scene_verify.add_argument("--report", type=Path, required=True)
    scene_preview = sub.add_parser("scene-preview", help="Render one archived PSScene asset")
    scene_preview.add_argument("--asset-id", required=True)
    scene_preview.add_argument("--output-root", type=Path, required=True)
    scene_preview.add_argument("--output", type=Path, required=True)
    scene_preview.add_argument("--snapshot")
    scene_preview.add_argument("--stretch", choices=("none", "p2-p98"), default="none")
    scene_preview.add_argument("--max-size", type=int, default=2048)
    scene_audit = sub.add_parser("scene-audit", help="Compute plan-scoped plot-local UDM2 quality")
    scene_audit.add_argument("--plan-id", required=True)
    scene_audit.add_argument("--research-polygons", type=Path, required=True)
    scene_audit.add_argument("--output", type=Path, required=True)
    scene_audit.add_argument("--snapshot")
    cube_plan = sub.add_parser("scene-cube-plan", help="Freeze offline Scenes sources on a fixed UTM or exact grid")
    cube_plan.add_argument("--source-root", type=Path, required=True)
    cube_plan.add_argument("--source-plan-id", required=True)
    cube_plan.add_argument("--snapshot")
    cube_plan.add_argument("--output", type=Path, required=True)
    _cube_arguments(cube_plan, required=True)
    cube_build = sub.add_parser("scene-cube-build", help="Build immutable local Scene Zarr segments; no Planet orders")
    cube_build.add_argument("--plan", type=Path, required=True)
    cube_build.add_argument("--source-root", type=Path, required=True)
    cube_build.add_argument("--output", type=Path, required=True)
    cube_build.add_argument("--max-slices", type=int, help="First N planned slices, including already committed ones")
    cube_build.add_argument("--execute", action="store_true")
    for name, help_text in (("scene-cube-status", "List committed Scene grid slices"),
                            ("scene-cube-index", "Publish/recover the Scene cube Parquet index"),
                            ("scene-cube-verify", "Verify every Scene cube file and decoded window")):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--output", type=Path, required=True)
        if name == "scene-cube-verify":
            command.add_argument("--report", type=Path, required=True)
    cube_point = sub.add_parser("scene-cube-point", help="Read a pixel time series from a pinned cube index")
    cube_point.add_argument("--output", type=Path, required=True)
    cube_point.add_argument("--snapshot")
    cube_point.add_argument("--product-id", required=True)
    cube_point.add_argument("--grid-id", required=True)
    cube_point.add_argument("--start", required=True, help="Inclusive timestamp with UTC offset")
    cube_point.add_argument("--end", required=True, help="Exclusive timestamp with UTC offset")
    cube_point.add_argument("--x", type=float, required=True)
    cube_point.add_argument("--y", type=float, required=True)
    cube_point.add_argument("--point-crs", default="EPSG:4326")
    cube_point.add_argument("--bands", type=int, nargs="+", required=True)
    cube_point.add_argument("--quality-policy", choices=("clear-only", "observed"), default="clear-only")
    quad_plan = sub.add_parser("quad-plan", help="Catalog complete quads and group monthly mosaics without ordering")
    quad_plan.add_argument("--candidates", type=Path, required=True)
    quad_plan.add_argument("--aois", type=Path, required=True)
    quad_plan.add_argument("--series-id", required=True)
    quad_plan.add_argument("--output", type=Path, required=True)
    quad_plan.add_argument("--all-candidates", action="store_true", help="Use all catalog rows, not only selected=true")
    quad_plan.add_argument("--batch-months", type=int, default=3)
    quad_plan.add_argument("--max-quad-months", type=int, default=12)
    quad_plan.add_argument("--include-archived", action="store_true",
                           help="Include previously archived Quad images for an explicit refresh or ancillary order")
    quad_plan.add_argument("--month-from", help="Inclusive YYYY-MM pilot start")
    quad_plan.add_argument("--month-through", help="Inclusive YYYY-MM pilot end")
    quad_run = sub.add_parser("quad-run", help="Run reviewed full-quad batches into Zarr without storing TIFF")
    quad_run.add_argument("--plan", type=Path, required=True)
    quad_run.add_argument("--output", type=Path, required=True)
    quad_run.add_argument("--max-batches", type=int, default=1)
    quad_run.add_argument("--max-asset-mib", type=int, default=512)
    quad_run.add_argument("--chunk-size", type=int, default=512)
    quad_run.add_argument("--poll-seconds", type=int, default=15)
    quad_run.add_argument("--max-wait-seconds", type=int, default=3600)
    quad_run.add_argument("--execute", action="store_true", help="Submit orders and ingest their assets")
    quad_run.add_argument("--acknowledge-http-400", action="store_true",
                          help="Retry a no-ID submitting receipt only when its previous POST was confirmed HTTP 400")
    quad_fetch = sub.add_parser("quad-fetch", help="Fetch full Quad imagery as Zarr pixels or original COG files")
    quad_fetch.add_argument("--plan", type=Path, required=True)
    quad_fetch.add_argument("--output", type=Path, required=True)
    quad_fetch.add_argument("--max-batches", type=int, default=1)
    quad_fetch.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    quad_fetch.add_argument("--max-asset-mib", type=int, default=512)
    quad_fetch.add_argument("--chunk-size", type=int, default=512)
    quad_fetch.add_argument("--format", choices=("zarr", "cog"), default="zarr",
                            help="zarr: native pixels (default); cog: exact source TIFF bytes in a separate root")
    quad_fetch.add_argument("--zarr-layout", choices=("b0", "legacy"), default="b0",
                            help="B0 preserves source JPEG chunks in Smonth shards; legacy uses Delta+Zstd")
    quad_fetch.add_argument("--min-free-gib", type=int, default=100,
                            help="Minimum disk space retained by transfers in GiB (default 100)")
    quad_fetch.add_argument("--refresh", action="store_true", help="Re-fetch already archived source imagery")
    quad_fetch.add_argument("--execute", action="store_true")
    quad_status = sub.add_parser("quad-status", help="Show committed Zarr components")
    quad_status.add_argument("--output", type=Path, required=True)
    quad_verify = sub.add_parser("quad-verify", help="Read back committed Zarr windows and compare ingestion hashes")
    quad_verify.add_argument("--output", type=Path, required=True)
    quad_verify.add_argument("--report", type=Path, required=True)
    quad_audit = sub.add_parser("quad-audit", help="Compute plot-local quality from committed full-quad Zarr")
    quad_audit.add_argument("--plan", type=Path, required=True)
    quad_audit.add_argument("--research-polygons", type=Path, required=True)
    quad_audit.add_argument("--output", type=Path, required=True)
    quad_audit.add_argument("--report", type=Path, required=True)
    canary_report = sub.add_parser("quad-stage-report", help="Report frozen-canary source states and promotion eligibility")
    canary_report.add_argument("--plan", type=Path, required=True)
    canary_report.add_argument("--output", type=Path, required=True)
    canary_report.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command.startswith("scene-cube-"):
            return _scene_cube(args)
        if args.command.startswith("basemap-"):
            return _basemap(args)
        if args.command == "series":
            return _series(args)
        if args.command == "catalog":
            return _catalog(args)
        if args.command == "scene-plan":
            from .scene_archive import build_plan
            budget_bytes = int(args.budget_gib * 2**30)
            plan, path = build_plan(candidates=args.candidates, windows=args.windows, aois=args.aois,
                                    root=args.output, profile=args.profile, extent_mode=args.extent_mode,
                                    budget_bytes=budget_bytes,
                                    max_asset_bytes=args.max_asset_mib * 2**20,
                                    min_free_gib=args.min_free_gib)
            print(json.dumps({"plan_id": plan["plan_id"], "profile": plan["profile"],
                              "selected_scenes": len(plan["selected_scene_ids"]),
                              "plan": str(path), "orders_submitted": 0}, ensure_ascii=False))
            return 0
        if args.command == "scene-fetch":
            from .scene_archive import SceneArchive
            from .scene_orders import fetch_plan
            if args.max_items < 1 or args.poll_seconds < 1 or args.max_wait_seconds < 1:
                raise ValueError("Scene item and time limits must be positive")
            plan = json.loads(args.plan.read_text(encoding="utf-8"))
            archive = SceneArchive(args.output)
            if args.cube_output:
                from .scene_fetch_cube import fetch_with_cube
                result = fetch_with_cube(client_factory=_client, archive=archive, plan=plan,
                                         root=args.cube_output, max_items=args.max_items,
                                         poll_seconds=args.poll_seconds, max_wait_seconds=args.max_wait_seconds,
                                         execute=args.execute, **_cube_options(args))
            else:
                if args.utm_epsg or args.grid or args.basemap_root or args.basemap_representation_id or args.budget_gib is not None:
                    raise ValueError("Cube grid and budget options require --cube-output")
                result = fetch_plan(_client() if args.execute else None, archive=archive, plan=plan,
                                    max_items=args.max_items, poll_seconds=args.poll_seconds,
                                    max_wait_seconds=args.max_wait_seconds, execute=args.execute)
                if args.execute:
                    from .scene_index import publish_snapshot
                    result["snapshot"] = publish_snapshot(archive).name
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "scene-status":
            from .scene_archive import SceneArchive
            print(json.dumps(SceneArchive(args.output).status(args.plan_id), ensure_ascii=False, indent=2))
            return 0
        if args.command == "scene-index":
            from .scene_archive import SceneArchive
            from .scene_index import publish_snapshot
            snapshot_path = publish_snapshot(SceneArchive(args.output))
            print(f"Published Scenes snapshot: {snapshot_path}")
            return 0
        if args.command == "scene-verify":
            from .scene_archive import SceneArchive
            from .scene_verify import verify_plan
            report = verify_plan(SceneArchive(args.output), args.plan_id, snapshot=args.snapshot)
            write_json(args.report, report)
            print(json.dumps({key: report[key] for key in
                              ("plan_id", "complete", "verified_asset_files", "corrupt_asset_files",
                               "snapshot", "accepted")}, ensure_ascii=False))
            return 0 if report["accepted"] else 1
        if args.command == "scene-preview":
            from .scene_preview import render_preview
            result = render_preview(root=args.output_root, asset_id=args.asset_id, output=args.output,
                                    snapshot=args.snapshot, stretch=args.stretch, max_size=args.max_size)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "scene-audit":
            from .scene_archive import SceneArchive, file_sha256
            from .scene_index import publish_snapshot
            from .scene_quality import audit_observation, load_research_polygons
            from .scene_reader import resolve_scene_assets
            archive = SceneArchive(args.output)
            plan = archive.plan(args.plan_id)
            polygons = load_research_polygons(args.research_polygons)
            plan_geometry_version = plan["source_hashes"]["aois"][:16]
            research_geometry_version = file_sha256(args.research_polygons)[:16]
            rows = []
            for plot_id, polygon in polygons.items():
                observations = resolve_scene_assets(
                    args.output, plot_id, "1900-01-01T00:00:00Z", "2200-01-01T00:00:00Z",
                    plan["profile"], plan_id=args.plan_id, input_id=plan["input_id"],
                    geometry_version=plan_geometry_version, snapshot=args.snapshot)
                for observation in observations:
                    rows.append(audit_observation(
                        archive=archive, input_id=plan["input_id"], plot_id=plot_id,
                        geometry_version=research_geometry_version, observation=observation,
                        geometry=polygon["geometry"], geometry_crs="OGC:CRS84", snapshot=args.snapshot))
            snapshot_path = publish_snapshot(archive)
            print(json.dumps({"quality_rows": len(rows), "snapshot": snapshot_path.name}, ensure_ascii=False))
            return 0
        if args.command == "quad-plan":
            from .quads import plan_quads, save_plan
            from .quad_orders import completed_quad_months
            from .direct_quads import completed_direct_quads
            snapshot_query = args.candidates.parent / "query.json"
            if snapshot_query.exists():
                original_series = json.loads(snapshot_query.read_text(encoding="utf-8")).get("series_id")
                if original_series != args.series_id:
                    raise ValueError("Candidate snapshot series_id differs from --series-id")
            for name, value in (("--month-from", args.month_from), ("--month-through", args.month_through)):
                if value:
                    parsed = date.fromisoformat(value + "-01")
                    if parsed.strftime("%Y-%m") != value:
                        raise ValueError(f"{name} requires YYYY-MM")
            rows = read_csv(args.candidates)
            if not args.all_candidates:
                rows = [row for row in rows if row.get("selected", "").lower() == "true"]
            if args.month_from and args.month_through and args.month_from > args.month_through:
                raise ValueError("--month-from is later than --month-through")
            if args.month_from:
                rows = [row for row in rows if row.get("period_start", "")[:7] >= args.month_from]
            if args.month_through:
                rows = [row for row in rows if row.get("period_start", "")[:7] <= args.month_through]
            completed = (set() if args.include_archived else
                         completed_quad_months(args.output, args.series_id) |
                         completed_direct_quads(args.output, args.series_id))
            plan = plan_quads(_client(), rows, load_aois(args.aois), args.series_id,
                              batch_months=args.batch_months, max_quad_months=args.max_quad_months,
                              completed_images=completed)
            plan_hash = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
            target = args.output / "plans" / f"quad_plan_{plan_hash}.json"
            save_plan(target, plan)
            save_plan(args.output / "plans" / "quad_plan.json", plan)
            print(f"Cataloged {len(plan['products'])} unique quad-months; "
                  f"{plan['already_archived_quad_months']} image assets already archived; "
                  f"{len(plan['batches'])} new batches: {target}")
            print("No image order was submitted.")
            return 0
        if args.command == "quad-run":
            from .quads import load_plan, order_for_batch
            from .quad_orders import run_batch
            if args.max_batches < 1 or args.max_asset_mib < 1 or args.poll_seconds < 1 or args.max_wait_seconds < 1:
                raise ValueError("Batch, asset and time limits must be positive")
            plan = load_plan(args.plan)
            batches = plan["batches"][:args.max_batches]
            for batch in batches:
                order_for_batch(batch)
            print(f"Selected {len(batches)} batches, {sum(batch['quad_months'] for batch in batches)} quad-months")
            for batch in batches:
                print(f"  {batch['batch_id']}: {len(batch['products'])} mosaics, {batch['quad_months']} quad-months")
            if not batches:
                print("All selected quad images are already archived; no order needed.")
                return 0
            if not args.execute:
                print("Preview only. Add --execute to submit these full-quad batches.")
                return 0
            client = _client()
            for batch in batches:
                report = run_batch(client, batch=batch, series_id=plan["series_id"], root=args.output,
                                   poll_seconds=args.poll_seconds, max_wait_seconds=args.max_wait_seconds,
                                   max_asset_bytes=args.max_asset_mib * 1024 * 1024,
                                   chunk_size=args.chunk_size,
                                   acknowledge_http_400=args.acknowledge_http_400)
                print(f"Ingested order {report['order_id']}: {report['counts']}, "
                      f"missing UDM2={len(report['missing_udm2'])}", flush=True)
            return 0
        if args.command == "quad-fetch":
            from .quads import load_plan
            from .direct_quads import fetch_quad
            from .cog_quads import fetch_cog
            from .resource_guard import TransferBudget
            if args.max_batches < 1 or args.max_asset_mib < 1 or not 1 <= args.chunk_size <= 2048:
                raise ValueError("Batch, asset and chunk limits must be positive")
            if args.format == "cog" and args.refresh:
                raise ValueError("COG refresh requires a new output root; do not use --refresh")
            if args.min_free_gib < 1:
                raise ValueError("--min-free-gib must be a positive integer")
            plan = load_plan(args.plan)
            selected = [(p["mosaic_id"], quad) for batch in plan["batches"][:args.max_batches]
                        for p in batch["products"] for quad in p["quad_ids"]]
            by_key = {(p["mosaic_id"], p["quad_id"]): p for p in plan["products"]}
            print(f"Selected {len(selected)} unique full Quad-month images across "
                  f"{min(args.max_batches, len(plan['batches']))} local batches")
            if not selected:
                print("All selected Quad images are already archived.")
                return 0
            if not args.execute:
                print(f"Preview only. Add --execute for direct Basemaps API transfer as {args.format}.")
                return 0
            _client()  # Check credentials before starting workers.
            budget = TransferBudget.from_plan(args.output, plan) if args.format == "zarr" else None
            pacer = _RequestPacer()
            def transfer(key):
                worker_client = _client(before_request=pacer)
                product = by_key[key]
                try:
                    if args.format == "cog":
                        return fetch_cog(worker_client, product=product, root=args.output,
                                         refresh=args.refresh, max_asset_bytes=args.max_asset_mib * 1024 * 1024,
                                         min_free_gib=args.min_free_gib)
                    return fetch_quad(worker_client, product=product, root=args.output,
                                      refresh=args.refresh, max_asset_bytes=args.max_asset_mib * 1024 * 1024,
                                      chunk_size=args.chunk_size, archive_format=args.zarr_layout,
                                      min_free_gib=args.min_free_gib, budget=budget)
                except Exception as exc:
                    print(f"Failed {product['month']} {product['quad_id']} ({product['mosaic_id']}): "
                          f"{type(exc).__name__}", file=sys.stderr, flush=True)
                    raise
            try:
                with ThreadPoolExecutor(max_workers=args.workers) as pool:
                    try:
                        for future in as_completed([pool.submit(transfer, key) for key in selected]):
                            result = future.result()
                            print(f"{result['month']} {result['quad_id']}: {result['status']} "
                                  f"{result['source_bytes']} bytes", flush=True)
                    except BaseException:
                        # Cancel queued work on errors or Ctrl+C. Context exit waits only
                        # for transfers already running, whose completed files remain valid.
                        pool.shutdown(wait=False, cancel_futures=True)
                        raise
            finally:
                if budget is not None:
                    budget.write_report(args.output / "qa" / "resource_guard_report.json")
            return 0
        if args.command == "quad-status":
            from .cube import active_components
            from .b0_archive import active_representations
            legacy = [{**row, "archive_format": "legacy", "identity": row["commit_key"]}
                      for row in active_components(args.output)]
            b0 = [{**row, "archive_format": "b0", "identity": row["representation_id"]}
                  for row in active_representations(args.output)]
            entries = legacy + b0
            print(json.dumps({"active_components": len(entries), "entries": [
                {key: row[key] for key in ("series_id", "mosaic_id", "quad_id", "month",
                                          "component", "store_path", "slot", "archive_format", "identity")}
                for row in entries]}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "quad-verify":
            from .cube import verify_active_components
            from .b0_archive import verify_active_representations
            records = verify_active_components(args.output) + verify_active_representations(args.output)
            write_json(args.report, {"records": records, "verified": sum(r["status"] == "verified" for r in records),
                                     "corrupt": sum(r["status"] == "corrupt" for r in records)})
            print(f"Verified {sum(r['status'] == 'verified' for r in records)}/{len(records)} components: {args.report}")
            return 1 if any(r["status"] == "corrupt" for r in records) else 0
        if args.command == "quad-audit":
            from .quads import load_plan
            from .quad_quality import audit_quad_plan
            rows = audit_quad_plan(root=args.output, plan=load_plan(args.plan),
                                   research_polygons=args.research_polygons, report=args.report)
            print(f"Audited {len(rows)} plot-months: {args.report}")
            return 0
        if args.command == "quad-stage-report":
            from .canary import stage_report
            from .quads import load_plan
            result = stage_report(root=args.output, plan=load_plan(args.plan), report=args.report)
            print(json.dumps({key: result[key] for key in
                              ("expected", "passed", "blocked", "failed", "pending", "promotion_eligible")},
                             ensure_ascii=False))
            return 0 if result["promotion_eligible"] else 1
        if args.max_orders < 1 or args.poll_seconds < 1 or args.max_wait_seconds < 1:
            raise ValueError("Order and time limits must be positive")
        return _download(args)
    except (KeyError, ValueError, RuntimeError, TimeoutError, FileExistsError, OSError, MemoryError) as exc:
        print(f"psgrits: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
