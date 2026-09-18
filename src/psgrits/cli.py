"""Command line entry points for a finite PlanetScope validation batch."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="psgrits", description="PlanetScope plot catalog and native Quad archive")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("series", help="List accessible Basemap series without ordering imagery")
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
    quad_fetch = sub.add_parser("quad-fetch", help="Fetch multi-month full Quad imagery directly into Zarr")
    quad_fetch.add_argument("--plan", type=Path, required=True)
    quad_fetch.add_argument("--output", type=Path, required=True)
    quad_fetch.add_argument("--max-batches", type=int, default=1)
    quad_fetch.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    quad_fetch.add_argument("--max-asset-mib", type=int, default=512)
    quad_fetch.add_argument("--chunk-size", type=int, default=512)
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
    args = parser.parse_args(argv)
    try:
        if args.command == "series":
            return _series(args)
        if args.command == "catalog":
            return _catalog(args)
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
            if args.max_batches < 1 or args.max_asset_mib < 1 or not 1 <= args.chunk_size <= 2048:
                raise ValueError("Batch, asset and chunk limits must be positive")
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
                print("Preview only. Add --execute for direct Basemaps API transfer into Zarr.")
                return 0
            _client()  # Check credentials before starting workers.
            def transfer(key):
                return fetch_quad(_client(), product=by_key[key], root=args.output,
                                  refresh=args.refresh, max_asset_bytes=args.max_asset_mib * 1024 * 1024,
                                  chunk_size=args.chunk_size)
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                for future in as_completed([pool.submit(transfer, key) for key in selected]):
                    result = future.result()
                    print(f"{result['month']} {result['quad_id']}: {result['status']} "
                          f"{result['source_bytes']} bytes", flush=True)
            return 0
        if args.command == "quad-status":
            from .cube import active_components
            entries = active_components(args.output)
            print(json.dumps({"active_components": len(entries), "entries": [
                {key: row[key] for key in ("series_id", "mosaic_id", "quad_id", "month",
                                          "component", "store_path", "slot", "commit_key")}
                for row in entries]}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "quad-verify":
            from .cube import verify_active_components
            records = verify_active_components(args.output)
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
        if args.max_orders < 1 or args.poll_seconds < 1 or args.max_wait_seconds < 1:
            raise ValueError("Order and time limits must be positive")
        return _download(args)
    except (ValueError, RuntimeError, TimeoutError, FileExistsError, OSError) as exc:
        print(f"psgrits: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
