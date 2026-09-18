import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import redirect_stdout
from uuid import uuid4

from psgrits.core import (
    API, _safe_relative, catalog, fulfill, load_aois, load_windows,
    order_request, pages, read_csv, request_hash, selected_candidates, window_bounds, write_csv,
)
from psgrits.cli import main


GEOMETRY = {"type": "Polygon", "coordinates": [[[-79.0, -1.0], [-78.99, -1.0], [-78.99, -0.99], [-79.0, -0.99], [-79.0, -1.0]]]}
AOIS = {"P001": {"aoi_id": "P001", "geometry": GEOMETRY}}


class FakeCatalogClient:
    def __init__(self):
        self.calls = []

    def json(self, method, url, body=None):
        self.calls.append((method, url, body))
        if "/quick-search" in url and method == "POST":
            return {"features": [{"id": "S1", "properties": {"acquired": "2021-03-20T18:00:00Z", "cloud_cover": 0.7},
                                  "assets": ["ortho_analytic_4b_sr", "ortho_udm2"],
                                  "_permissions": ["assets.ortho_analytic_4b_sr:download", "assets.ortho_udm2:download"]}],
                    "_links": {"_next": API + "/data/v1/next"}}
        if "/data/v1/next" in url:
            return {"features": [{"id": "S2", "properties": {"acquired": "2021-03-21T00:00:00Z"}}], "_links": {}}
        if "/mosaics/M1/quads/" in url:
            return {"items": [{"id": "Q1"}], "_links": {}}
        if "/mosaics/" in url:
            return {"mosaics": [{"id": "M1", "name": "monthly_2021_03", "interval": "1 mon",
                                 "first_acquired": "2021-03-01T00:00:00Z", "last_acquired": "2021-04-01T00:00:00Z"},
                                {"id": "M0", "name": "monthly_2021_02", "interval": "1 mon",
                                 "first_acquired": "2021-02-01T00:00:00Z", "last_acquired": "2021-03-01T00:00:00Z"}], "_links": {}}
        raise AssertionError(url)


class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project = Path(__file__).resolve().parents[1]
        workspace = project.parents[1]
        cls.run_dir = workspace / ".tmp" / "tests" / "psgrits" / uuid4().hex[:8]
        cls.run_dir.mkdir(parents=True, exist_ok=False)

    def test_dates_are_inclusive_at_input_but_half_open_at_api(self):
        start, end = window_bounds({"window_id": "W1", "start_date": "2021-03-20", "end_date": "2021-03-20"})
        self.assertEqual((start, end), ("2021-03-20T00:00:00Z", "2021-03-21T00:00:00Z"))

    def test_catalog_pagination_end_date_and_mosaic_selection(self):
        windows = [
            {"window_id": "W1", "plot_id": "P001", "source_kind": "scenes", "start_date": "2021-03-20", "end_date": "2021-03-20"},
            {"window_id": "W2", "plot_id": "P001", "source_kind": "basemaps", "start_date": "2021-03-20", "end_date": "2021-03-20"},
        ]
        fake = FakeCatalogClient()
        rows, searches = catalog(fake, AOIS, windows, "SERIES")
        self.assertEqual({row["source_id"] for row in rows}, {"S1", "M1"})
        scene = next(row for row in rows if row["source_kind"] == "scenes")
        self.assertEqual(scene["download_permission"], "yes")
        self.assertEqual(scene["selected"], "false")
        self.assertEqual(next(row for row in rows if row["source_kind"] == "basemaps")["footprint_overlap"], "quad_bbox_intersects")
        self.assertEqual(fake.calls[0][2]["filter"]["config"]["lt"], "2021-03-21T00:00:00Z")
        self.assertEqual(len(searches), 2)

    def test_mosaic_ending_at_window_start_is_excluded(self):
        rows, _ = catalog(FakeCatalogClient(), AOIS, [{"window_id": "W", "plot_id": "P001",
                             "source_kind": "basemaps", "start_date": "2021-03-01", "end_date": "2021-03-31"}], "SERIES")
        self.assertEqual([row["source_id"] for row in rows], ["M1"])

    def test_basemap_without_local_quads_is_not_selected(self):
        class NoQuads(FakeCatalogClient):
            def json(self, method, url, body=None):
                if "/quads/" in url:
                    return {"items": [], "_links": {}}
                return super().json(method, url, body)
        rows, _ = catalog(NoQuads(), AOIS, [{"window_id": "W", "plot_id": "P001", "source_kind": "basemaps",
                                           "start_date": "2021-03-01", "end_date": "2021-03-31"}], "SERIES")
        self.assertEqual(rows, [])

    def test_catalog_command_freezes_selected_months_and_reports_gaps(self):
        with tempfile.TemporaryDirectory(dir=self.run_dir) as location:
            folder = Path(location)
            aoi_path = folder / "aois.geojson"
            aoi_path.write_text(json.dumps({"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {"plot_id": "P001"}, "geometry": GEOMETRY}]}), encoding="utf-8")
            windows_path = folder / "time_windows.csv"
            write_csv(windows_path, [{"window_id": "W", "plot_id": "P001", "source_kind": "basemaps",
                                      "start_date": "2021-03-01", "end_date": "2021-04-30"}],
                      ("window_id", "plot_id", "source_kind", "start_date", "end_date"))
            with patch("psgrits.cli._client", return_value=FakeCatalogClient()), redirect_stdout(io.StringIO()):
                self.assertEqual(main(["catalog", "--aois", str(aoi_path), "--windows", str(windows_path),
                                       "--series-id", "SERIES", "--select-all", "--output", str(folder / "out")]), 0)
            snapshot = next((folder / "out" / "searches").iterdir())
            self.assertEqual(read_csv(snapshot / "candidates.csv")[0]["selected"], "true")
            self.assertEqual([r["status"] for r in read_csv(snapshot / "month_coverage.csv")], ["found", "no_mosaic_listed"])
            self.assertTrue((snapshot / "results.json").is_file())

    def test_order_tools_are_product_specific_and_selection_explicit(self):
        with tempfile.TemporaryDirectory(dir=self.run_dir) as location:
            csv_path = Path(location) / "candidates.csv"
            rows = [dict(candidate_id="X", window_ids="W1", plot_id="P001", aoi_id="P001", source_kind="basemaps",
                         source_id="M1", mosaic_name="mosaic", acquired_utc="", period_start="", period_end="",
                         footprint_overlap="", scene_cloud_cover="", assets_available="unknown", download_permission="unknown",
                         selected="true", selection_reason=""),
                    dict(candidate_id="Y", window_ids="W2", plot_id="P001", aoi_id="P001", source_kind="scenes",
                         source_id="S1", mosaic_name="", acquired_utc="", period_start="", period_end="",
                         footprint_overlap="", scene_cloud_cover="", assets_available="unknown", download_permission="unknown",
                         selected="false", selection_reason="")]
            write_csv(csv_path, rows)
            self.assertEqual([row["source_id"] for row in selected_candidates(csv_path)], ["M1"])
            self.assertEqual(order_request(rows[0], GEOMETRY, "analytic_sr_udm2")["tools"], [{"clip": {}}])
            self.assertEqual(order_request(rows[1], GEOMETRY, "analytic_sr_udm2")["tools"], [{"clip": {"aoi": GEOMETRY}}])

            aoi_path = Path(location) / "aois.geojson"
            aoi_path.write_text(json.dumps({"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {"plot_id": "P001"}, "geometry": GEOMETRY}]}), encoding="utf-8")
            output = io.StringIO()
            with patch.dict(os.environ, {"PL_API_KEY": ""}), redirect_stdout(output):
                self.assertEqual(main(["download", "--candidates", str(csv_path), "--aois", str(aoi_path),
                                       "--output", str(Path(location) / "output")]), 0)
            self.assertIn("Preview only", output.getvalue())
            self.assertFalse((Path(location) / "output").exists())

    def test_safe_delivery_path(self):
        for bad in ("../escape.tif", "/absolute.tif", "C:/escape.tif", "//server/share.tif"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _safe_relative(bad)

    def test_order_resume_manifest_hash_and_no_duplicate_post(self):
        payload = b"II*\x00mock-tiff"
        filename = "PSScene/test_clip.tif"
        manifest = {"files": [{"path": filename, "size": len(payload), "digests": {"sha256": hashlib.sha256(payload).hexdigest()}}]}

        class FakeOrderClient:
            def __init__(self):
                self.posts = 0

            def json(self, method, url, body=None):
                if method == "POST":
                    self.posts += 1
                    return {"id": "order-1", "state": "queued"}
                return {"id": "order-1", "state": "success", "_links": {"results": [
                    {"name": "order-1/manifest.json", "location": "https://example.org/manifest"},
                    {"name": "order-1/" + filename, "location": "https://example.org/tiff"},
                ]}}

        def fake_download(url, destination):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(json.dumps(manifest).encode() if url.endswith("manifest") else payload)

        request = order_request({"source_kind": "scenes", "source_id": "S1", "candidate_id": "X", "aoi_id": "P001"}, GEOMETRY, "analytic_sr_udm2")
        with tempfile.TemporaryDirectory(dir=self.run_dir) as location, patch("psgrits.core._download", side_effect=fake_download), patch("psgrits.core._raster_header", return_value={}):
            root = Path(location)
            client = FakeOrderClient()
            fulfill(client, request, root, 1, 10)
            fulfill(client, request, root, 1, 10)
            self.assertEqual(client.posts, 1)
            self.assertEqual((root / "downloads" / "order-1" / filename).read_bytes(), payload)
            receipt = json.loads((root / "requests" / request_hash(request) / "receipt.json").read_text())
            self.assertEqual(receipt["state"], "verified")


if __name__ == "__main__":
    unittest.main()
