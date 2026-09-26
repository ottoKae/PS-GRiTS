"""Offline provider contract for cadence-independent Basemap plans."""

import copy
import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlparse
from unittest.mock import patch

from psgrits.basemap_plan import (CADENCES, catalog_basemaps, digest, load_candidates, load_plan,
                                  make_plan, validate_plan, write_candidates)
from psgrits.core import PlanetAPIError
from psgrits.cli import main


class Provider:
    def __init__(self, series, mosaics):
        self.series = series
        self.mosaics = mosaics
        self.calls = []

    def json(self, method, url, body=None):
        self.calls.append((method, url))
        parts = urlparse(url).path.strip("/").split("/")
        if parts[2] == "series":
            series = self.series[parts[3]]
            if len(parts) == 4:
                return {key: value for key, value in series.items() if key != "mosaics"}
            return {"mosaics": [self.mosaics[key] for key in series["mosaics"]]}
        if len(parts) == 3:
            return {"mosaics": list(self.mosaics.values())}
        if len(parts) == 4:
            return self.mosaics[parts[3]]
        return {"items": [{"id": "q1", "bbox": [0, 0, 1, 1],
                           "_links": {"download": "https://signed.example/secret"}},
                          {"id": "bbox-only", "bbox": [1.5, 1.5, 1.9, 1.9]}]}


AOIS = {"plot": {"aoi_id": "aoi", "geometry": {"type": "Polygon", "coordinates": [
    [[0, 0], [2, 0], [0, 2], [0, 0]]]}}}


def window(end, start="2025-01-01", window_id="window"):
    return {"window_id": window_id, "plot_id": "plot", "source_kind": "basemaps",
            "start_date": start, "end_date": end}


def monthly_provider():
    mosaics = {}
    for month in range(1, 13):
        next_month = f"2025-{month + 1:02d}-01" if month < 12 else "2026-01-01"
        mosaic_id = f"m{month:02d}"
        mosaics[mosaic_id] = {"id": mosaic_id, "name": f"Monthly {month}", "interval": "1 mon",
                              "first_acquired": f"2025-{month:02d}-01T00:00:00Z",
                              "last_acquired": next_month + "T00:00:00Z", "datatype": "visual",
                              "item_types": ["PSScene"], "_links": {"self": "https://api.planet.com/private"}}
    return Provider({"series": {"id": "series", "interval": "1 mon", "mosaics": list(mosaics)}}, mosaics)


def plan_for(rows):
    return make_plan(rows, budget_bytes=1024 ** 3, max_asset_bytes=100 * 1024 ** 2, min_free_gib=1)


def multicadence_provider():
    intervals = ("p1w", "14 days", "1 mon", "3 months", "6 months", "1 year", "provider-custom", "")
    mosaics = {kind: {"id": kind, "name": "weekly monthly quarterly annual", "interval": interval,
                      "first_acquired": "2025-01-01T00:00:00Z", "last_acquired": "2025-03-31T23:59:59Z"}
               for kind, interval in zip(CADENCES, intervals)}
    mosaics["daily"] = dict(mosaics["weekly"], id="daily", interval="daily")
    return Provider({}, mosaics)


class BasemapPlanTests(unittest.TestCase):
    def test_provider_cadence_or_filter_is_independent_of_acquisition_windows(self):
        provider = multicadence_provider()
        unfiltered, _ = catalog_basemaps(provider, AOIS, [window("2025-03-31")], all_mosaics=True)
        self.assertEqual({row["cadence_kind"] for row in unfiltered}, set(CADENCES) | {"daily"})
        for kinds in (("weekly", "biweekly"), ("weekly", "biweekly", "monthly", "quarterly"), CADENCES):
            with self.subTest(kinds=kinds):
                provider.calls.clear()
                rows, snapshot = catalog_basemaps(provider, AOIS, [window("2025-03-31")],
                                                   all_mosaics=True, cadences=kinds)
                self.assertEqual({row["cadence_kind"] for row in rows}, set(kinds))
                self.assertEqual(len({row["product_id"] for row in rows}), len(rows))
                self.assertEqual({row["quad_id"] for row in rows}, {"q1"})
                selected = {"kinds": sorted(kinds), "operator": "any", "basis": "provider_interval"}
                self.assertEqual(snapshot["cadence_selection"], selected)
                filtered = {entry["mosaic_id"] for entry in snapshot["diagnostics"] if entry["reason"] == "cadence_filtered"}
                self.assertEqual(filtered, (set(CADENCES) | {"daily"}) - set(kinds))
                self.assertFalse(any(f"/{kind}/quads/" in url for kind in filtered for _, url in provider.calls))
                plan = plan_for(rows)
                self.assertTrue(all(member["cadence_selection"] == selected for member in plan["memberships"]))
                expected_products = [product for product in plan_for(unfiltered)["products"] if product["cadence_kind"] in kinds]
                self.assertEqual(plan["products"], expected_products)
                self.assertTrue(all(row["nominal_start_utc"] is None for row in rows))
        # A weekly request still applies to the entire explicitly supplied date window.
        weekly, _ = catalog_basemaps(provider, AOIS, [window("2025-12-31")], all_mosaics=True, cadences=["weekly"])
        self.assertEqual([row["cadence_kind"] for row in weekly], ["weekly"])
        with self.assertRaisesRegex(ValueError, "cadences"):
            catalog_basemaps(provider, AOIS, [], all_mosaics=True, cadences=["fortnightly-name-guess"])

    def test_series_interval_fallback_and_explicit_mosaic_do_not_bypass_cadence(self):
        provider = multicadence_provider()
        provider.series = {"biweekly-series": {"id": "biweekly-series", "interval": "p2w", "mosaics": ["unknown", "monthly"]}}
        rows, _ = catalog_basemaps(provider, AOIS, [], series_ids=["biweekly-series"], cadences=["biweekly"])
        self.assertEqual([row["mosaic_id"] for row in rows], ["unknown"])
        self.assertEqual(rows[0]["cadence_kind"], "biweekly")
        rows, snapshot = catalog_basemaps(provider, AOIS, [], mosaic_ids=["monthly"], cadences=["weekly"])
        self.assertEqual(rows, [])
        self.assertEqual(snapshot["diagnostics"][0]["reason"], "cadence_filtered")

    def test_cli_repeated_cadence_freezes_selection_and_default_does_not_filter(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            for args, expected in (([], set(CADENCES) | {"daily"}),
                                   (["--cadence", "weekly", "--cadence", "biweekly", "--cadence", "weekly"], {"weekly", "biweekly"})):
                with self.subTest(args=args), patch("psgrits.cli._client", return_value=multicadence_provider()), \
                        patch("psgrits.cli.load_aois", return_value=AOIS), contextlib.redirect_stdout(io.StringIO()) as stdout:
                    result = main(["basemap-catalog", "--aois", "unused.geojson", "--all-mosaics", "--select-all",
                                   "--output", str(output), *args])
                    self.assertEqual(result, 0)
                    found = json.loads(stdout.getvalue())
                    rows = load_candidates(Path(found["candidates"]))
                    self.assertEqual({row["cadence_kind"] for row in rows}, expected)
                    snapshot = json.loads(Path(found["catalog"]).read_text())
                    self.assertEqual(snapshot["cadence_selection"]["kinds"], sorted(expected) if args else [])
                    plan = plan_for(rows)
                    self.assertEqual({product["cadence_kind"] for product in plan["products"]}, expected)

    def test_monthly_windows_deduplicate_sources_and_preserve_memberships(self):
        for end, expected in (("2025-03-31", 3), ("2025-06-30", 6), ("2025-12-31", 12)):
            rows, _ = catalog_basemaps(monthly_provider(), AOIS, [window(end)], series_ids=["series"])
            self.assertEqual(sum(row["selected"] for row in rows), expected)
        windows = [window(end, window_id=name) for name, end in
                   (("q1", "2025-03-31"), ("half", "2025-06-30"), ("year", "2025-12-31"))]
        rows, snapshot = catalog_basemaps(monthly_provider(), AOIS, windows, series_ids=["series"])
        self.assertEqual(len(rows), 12)
        self.assertEqual(len(next(row for row in rows if row["mosaic_id"] == "m01")["memberships"]), 3)
        self.assertEqual({row["quad_id"] for row in rows}, {"q1"})
        self.assertNotIn("signed.example", json.dumps(rows))
        self.assertEqual(snapshot["selected_count"], 12)
        self.assertTrue(all(row["nominal_start_utc"] is None for row in rows))

    def test_variants_standalone_unknown_time_and_same_period_coexist(self):
        provider = monthly_provider()
        first = provider.mosaics["m01"]
        for name, interval, item_type in (("quarter", "3 months", "SkySatCollect"),
                                          ("half", "6 months", "PSScene"),
                                          ("year", "1 year", "PSScene"),
                                          ("custom", "future cadence", "FutureSensor")):
            provider.mosaics[name] = dict(first, id=name, interval=interval, item_types=[item_type],
                                         product_type="provider-specific", normalization="unspecified")
            provider.series[name] = {"id": name, "interval": interval, "mosaics": [name]}
        provider.mosaics["revision"] = dict(first, id="revision")
        provider.series["series"]["mosaics"].append("revision")
        provider.mosaics["undated"] = {"id": "undated", "name": "Unknown date", "interval": ""}
        rows, snapshot = catalog_basemaps(provider, AOIS, [window("2025-03-31")],
                                          series_ids=list(provider.series), all_mosaics=True)
        self.assertEqual({"monthly", "quarterly", "semiannual", "annual", "custom", "unknown"},
                         {row["cadence_kind"] for row in rows})
        undated = next(row for row in rows if row["mosaic_id"] == "undated")
        self.assertFalse(undated["selected"])
        self.assertEqual(undated["series_id"], "")
        self.assertIn("uncertain_time", {item["reason"] for item in snapshot["diagnostics"]})
        self.assertEqual(len({row["product_id"] for row in rows}), len(rows))
        explicit, _ = catalog_basemaps(provider, AOIS, [window("2025-03-31")], mosaic_ids=["undated"])
        self.assertTrue(explicit[0]["selected"])
        self.assertEqual(explicit[0]["memberships"][0]["selection_reason"], "explicit_mosaic_unknown_time")
        no_filter, _ = catalog_basemaps(provider, AOIS, [], all_mosaics=True)
        self.assertTrue(all(row["selected"] for row in no_filter))

    def test_permissions_and_endpoint_ambiguity_are_reported(self):
        provider = monthly_provider()
        provider.mosaics["m02"]["quad_download"] = False
        provider.mosaics["m03"]["first_acquired"] = "invalid"
        rows, snapshot = catalog_basemaps(provider, AOIS, [window("2025-03-31", start="2025-02-01")],
                                          series_ids=["series"], mosaic_ids=["m02"])
        by_id = {row["mosaic_id"]: row for row in rows}
        self.assertFalse(by_id["m01"]["selected"])
        self.assertNotIn("m02", by_id)
        self.assertFalse(by_id["m03"]["selected"])
        reasons = {item["reason"] for item in snapshot["diagnostics"]}
        self.assertTrue({"uncertain_end_boundary", "permission_denied", "uncertain_time"} <= reasons)
        by_id["m01"]["selected"] = True
        by_id["m01"]["download_permission"] = "denied"
        with self.assertRaisesRegex(ValueError, "permission"):
            plan_for([by_id["m01"]])

    def test_declared_denial_skips_quad_endpoint_without_losing_other_products(self):
        provider = monthly_provider()
        provider.mosaics["m02"]["quad_download"] = False
        actual_json = provider.json

        def reject_denied_quad(method, url, body=None):
            if urlparse(url).path.endswith("/m02/quads/"):
                raise PlanetAPIError(401, urlparse(url).path, "insufficient privileges")
            return actual_json(method, url, body)

        provider.json = reject_denied_quad
        rows, snapshot = catalog_basemaps(provider, AOIS, [], all_mosaics=True)
        self.assertEqual(len(rows), 11)
        self.assertNotIn("m02", {row["mosaic_id"] for row in rows})
        self.assertEqual(len(snapshot["sources"]), 12)
        self.assertTrue(any(item["mosaic_id"] == "m02" and item["reason"] == "permission_denied"
                            for item in snapshot["diagnostics"]))
        self.assertFalse(any("/m02/quads/" in url for _, url in provider.calls))
        provider = monthly_provider()
        provider.series["series"]["quad_download"] = False
        rows, snapshot = catalog_basemaps(provider, AOIS, [], series_ids=["series"])
        self.assertEqual(rows, [])
        self.assertEqual(len(snapshot["sources"]), 12)
        self.assertEqual({item["reason"] for item in snapshot["diagnostics"]}, {"permission_denied"})
        self.assertFalse(any("/quads/" in url for _, url in provider.calls))

    def test_frozen_plan_integrity_csv_and_namespace(self):
        rows, _ = catalog_basemaps(monthly_provider(), AOIS, [window("2025-03-31")], series_ids=["series"])
        plan = plan_for(rows)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "plan.json"
            path.write_text(json.dumps(plan), encoding="utf-8")
            self.assertEqual(load_plan(path), plan)
            csv_path = Path(temporary) / "candidates.csv"
            write_candidates(csv_path, rows)
            self.assertEqual(load_candidates(csv_path), rows)
            with csv_path.open(encoding="utf-8-sig", newline="") as stream:
                csv_rows = list(csv.DictReader(stream))
            csv_rows[0]["selected"] = "false"
            with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=csv_rows[0].keys())
                writer.writeheader()
                writer.writerows(csv_rows)
            self.assertFalse(load_candidates(csv_path)[0]["selected"])
        self.assertTrue(all("memberships" not in product and "selected" not in product for product in plan["products"]))
        rows[0]["mosaic_metadata"]["name"] = "changed after freezing"
        self.assertNotIn("changed after freezing", json.dumps(plan))
        altered = copy.deepcopy(plan)
        altered["budget"]["budget_bytes"] += 1
        with self.assertRaisesRegex(ValueError, "identity"):
            validate_plan(altered)
        altered["plan_id"] = digest({key: val for key, val in altered.items() if key != "plan_id"})
        self.assertEqual(validate_plan(altered), altered)
        for name, value in (("quad_id", "../outside"), ("product_id", "forged")):
            altered = copy.deepcopy(plan)
            altered["products"][0][name] = value
            altered["source_hash"] = digest(altered["products"])
            altered["input_hash"] = digest({"products": altered["products"], "memberships": altered["memberships"]})
            altered["plan_id"] = digest({key: val for key, val in altered.items() if key != "plan_id"})
            with self.assertRaises(ValueError):
                validate_plan(altered)

    def test_explicit_candidate_selection_is_separate_from_time_eligibility(self):
        provider = monthly_provider()
        provider.mosaics["undated"] = {"id": "undated", "name": "Unknown date"}
        rows, _ = catalog_basemaps(provider, AOIS, [window("2025-03-31")], all_mosaics=True)
        row = next(row for row in rows if row["mosaic_id"] == "undated")
        self.assertFalse(row["catalog_selected"])
        row["selected"] = True
        plan = plan_for([row])
        member = plan["memberships"][0]
        self.assertTrue(member["selected"])
        self.assertFalse(member["catalog_selected"])
        self.assertEqual(member["selection_override"], "explicit_candidate_selection")
        self.assertNotIn("catalog_selected", plan["products"][0])
        rows, _ = catalog_basemaps(provider, AOIS,
                                  [window("2025-01-31", window_id="jan"),
                                   window("2025-02-28", start="2025-02-01", window_id="feb")], series_ids=["series"])
        plan = plan_for(rows)
        jan = [member for member in plan["memberships"] if member["mosaic_id"] == "m01"]
        self.assertEqual([member["window_id"] for member in jan], ["jan"])
        for kwargs in ({"min_free_gib": 0}, {"chunk_size": 2049}):
            arguments = dict(budget_bytes=100, max_asset_bytes=10, min_free_gib=1, chunk_size=512)
            arguments.update(kwargs)
            with self.assertRaises(ValueError):
                make_plan(rows, **arguments)

    def test_refresh_identity_budget_bounds_and_partial_catalog_access(self):
        provider = monthly_provider()
        rows, _ = catalog_basemaps(provider, AOIS, [window("2025-03-31")], series_ids=["series"])
        arguments = dict(budget_bytes=100, max_asset_bytes=10, min_free_gib=1)
        original = make_plan(rows, **arguments)
        refreshed = make_plan(rows, **arguments, refresh_id="new-source-check")
        self.assertNotEqual(original["plan_id"], refreshed["plan_id"])
        self.assertEqual(original["source_hash"], refreshed["source_hash"])
        self.assertEqual(original["products"], refreshed["products"])
        self.assertEqual(make_plan(rows, **arguments, refresh_id="new-source-check"), refreshed)
        for refresh_id in ("", "../outside", 17):
            with self.assertRaises(ValueError):
                make_plan(rows, **arguments, refresh_id=refresh_id)
        for name in ("budget_bytes", "max_asset_bytes"):
            with self.assertRaises(ValueError):
                make_plan(rows, **(arguments | {name: 2 ** 63}))
        actual_json = provider.json

        def partial_access(method, url, body=None):
            path = urlparse(url).path
            for mosaic_id, status in (("m01", 403), ("m02", 404)):
                if path.endswith(f"/{mosaic_id}/quads/"):
                    raise PlanetAPIError(status, path)
            return actual_json(method, url, body)

        provider.json = partial_access
        rows, snapshot = catalog_basemaps(provider, AOIS, [window("2025-03-31")], all_mosaics=True)
        self.assertEqual([row["mosaic_id"] for row in rows], ["m03"])
        self.assertEqual(len(snapshot["sources"]), 12)
        self.assertTrue({"quad_access_denied", "quad_not_found"} <= {item["reason"] for item in snapshot["diagnostics"]})
        for status in (401, 429, 500):
            def failing(method, url, body=None):
                if "/quads/" in url:
                    raise PlanetAPIError(status, urlparse(url).path)
                return actual_json(method, url, body)
            provider.json = failing
            with self.assertRaises(PlanetAPIError) as caught:
                catalog_basemaps(provider, AOIS, [], all_mosaics=True)
            self.assertEqual(caught.exception.status_code, status)


if __name__ == "__main__":
    unittest.main()
