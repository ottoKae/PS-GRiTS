import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from urllib.error import HTTPError

from psgrits.cube import active_components, ingest_raster, verify_active_components
from psgrits.core import PlanetAPIError, PlanetClient
from psgrits.direct_quads import completed_direct_quads, fetch_quad
from psgrits.quad_quality import audit_quad_plan
from psgrits.quad_orders import _order_ready, completed_quad_months, run_batch
from psgrits.quads import classify_manifest_path, load_plan, order_for_batch, plan_quads, save_plan


class QuadPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project = Path(__file__).resolve().parents[1]
        workspace = project.parents[1]
        cls.run_dir = workspace / ".tmp" / "tests" / "psgrits" / uuid4().hex[:8]
        cls.run_dir.mkdir(parents=True, exist_ok=False)

    def raster_bytes(self, red: int = 12, *, count: int = 4, dtype: str = "uint8") -> bytes:
        import numpy as np
        from rasterio.io import MemoryFile
        from rasterio.transform import from_origin
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", width=24, height=24, count=count, dtype=dtype,
                             crs="EPSG:3857", transform=from_origin(0, 24, 1, 1)) as source:
                values = np.zeros((count, 24, 24), dtype=dtype)
                values[0] = red
                values[1] = 5
                values[3] = 255
                values[3, 8:, 8:] = 0
                source.write(values)
            return bytes(memory.getbuffer())

    def product(self, month: str) -> dict:
        return {"series_id": "SERIES", "mosaic_id": "M" + month.replace("-", ""),
                "quad_id": "572-1019", "month": month}

    def ingest(self, root: Path, month: str, data: bytes) -> dict:
        manifest = {"path": f"mosaic/{self.product(month)['quad_id']}.tif", "size": len(data),
                    "digests": {"sha256": hashlib.sha256(data).hexdigest()}}
        return ingest_raster(io.BytesIO(data), root=root, product=self.product(month),
                             component="image", manifest_entry=manifest, chunk_size=8)

    def udm_bytes(self) -> bytes:
        import numpy as np
        from rasterio.io import MemoryFile
        from rasterio.transform import from_origin
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", width=24, height=24, count=8, dtype="uint8",
                             crs="EPSG:3857", transform=from_origin(0, 24, 1, 1)) as source:
                values = np.zeros((8, 24, 24), dtype="uint8")
                values[0] = 1
                values[0, :12] = 0
                values[5, :12] = 1
                source.write(values)
            return bytes(memory.getbuffer())

    def test_multi_month_quad_plan_deduplicates_and_preserves_plot_membership(self):
        aoi = {"aoi_id": "A", "geometry": {"type": "Polygon", "coordinates": [
            [[0.1, 0.1], [0.8, 0.1], [0.8, 0.8], [0.1, 0.8], [0.1, 0.1]]]}}
        aois = {"P1": aoi, "P2": {"aoi_id": "B", "geometry": aoi["geometry"]}}
        rows = [{"source_kind": "basemaps", "source_id": f"M{month}",
                 "mosaic_name": f"monthly_{month}", "period_start": f"2026-{month}-01T00:00:00Z",
                 "plot_id": plot_id, "aoi_id": aois[plot_id]["aoi_id"]}
                for month in ("01", "02", "03") for plot_id in aois]

        class Client:
            calls = 0

            def json(self, method, url, body=None):
                self.calls += 1
                return {"items": [{"id": "Q1", "bbox": [0, 0, 1, 1]},
                                  {"id": "Q2", "bbox": [1.1, 1.1, 2, 2]}], "_links": {}}

        client = Client()
        plan = plan_quads(client, rows, aois, "SERIES", batch_months=3)
        self.assertEqual(len(plan["products"]), 3)
        self.assertEqual(len(plan["memberships"]), 6)
        self.assertEqual(len(plan["batches"]), 1)
        with self.assertRaisesRegex(ValueError, "only one Basemap product"):
            order_for_batch(plan["batches"][0])
        self.assertEqual(plan["batches"][0]["quad_months"], 3)
        with tempfile.TemporaryDirectory(dir=self.run_dir) as tmp:
            target = Path(tmp) / "plan.json"
            save_plan(target, plan)
            self.assertEqual(load_plan(target), plan)
        reduced = plan_quads(Client(), rows, aois, "SERIES", batch_months=3,
                             completed_images={("M01", "Q1")})
        self.assertEqual(len(reduced["products"]), 3)
        self.assertEqual(reduced["already_archived_quad_months"], 1)
        self.assertEqual(reduced["batches"][0]["quad_months"], 2)

    def test_manifest_maps_month_and_rejects_clipped_asset(self):
        batch = {"products": [{"mosaic_id": "M1", "mosaic_name": "monthly_01", "quad_ids": ["Q1"]}]}
        self.assertEqual(classify_manifest_path("monthly_01/Q1_udm2.tif", batch), ("M1", "Q1", "udm2"))
        self.assertEqual(classify_manifest_path("monthly_01/Q1_ortho_udm.tif", batch), ("M1", "Q1", "legacy_udm"))
        with self.assertRaises(ValueError):
            classify_manifest_path("monthly_01/Q1_quad_clip.tif", batch)

    def test_memory_ingest_backfill_reuse_revision_and_no_tiff_output(self):
        import zarr
        with tempfile.TemporaryDirectory(dir=self.run_dir) as tmp:
            root = Path(tmp)
            data = self.raster_bytes()
            january = self.ingest(root, "2026-01", data)
            march = self.ingest(root, "2026-03", data)
            february = self.ingest(root, "2026-02", data)
            self.assertEqual(self.ingest(root, "2026-01", data)["status"], "reused")
            self.assertEqual(len(active_components(root)), 3)
            cube = zarr.open_group(str(root / january["store_path"]), mode="r")
            self.assertEqual(cube.attrs["width"], 24)
            self.assertEqual(cube.attrs["band_count"], 4)
            self.assertIn("Mercator", cube.attrs["crs_wkt"])
            self.assertEqual(cube["time"][:3].tolist(), [202601, 202602, 202603])
            self.assertEqual(cube["image"]["band_1"][0, 0, 0], 12)
            self.assertEqual(cube["image"]["band_1"][1, 0, 0], 12)
            self.assertEqual(cube["image"]["band_1"][2, 0, 0], 12)
            self.assertEqual(cube["image"]["mask_1"][0, 12, 12], 0)
            self.assertEqual(january["store_path"], february["store_path"])
            self.assertEqual(january["store_path"], march["store_path"])
            changed = self.ingest(root, "2026-01", self.raster_bytes(33))
            self.assertIn("revisions/", changed["store_path"])
            self.assertEqual(cube["image"]["band_1"][0, 0, 0], 12)
            self.assertEqual(zarr.open_group(str(root / changed["store_path"]), mode="r")["image"]["band_1"][0, 0, 0], 33)
            self.assertEqual(len(active_components(root)), 3)
            self.assertEqual(list(root.rglob("*.tif")), [])
            self.assertEqual(list(root.rglob("*.part")), [])
            self.assertTrue(all(row["status"] == "verified" for row in verify_active_components(root)))
            self.assertEqual(self.ingest(root, "2026-01", data)["status"], "reactivated")
            current_january = next(row for row in active_components(root) if row["month"] == "2026-01")
            self.assertEqual(current_january["store_path"], january["store_path"])
            self.assertEqual(self.ingest(root, "2026-01", self.raster_bytes(33))["status"], "reactivated")
            changed_array = zarr.open_group(str(root / changed["store_path"]), mode="a")["image"]["band_1"]
            changed_array[0, 0, 0] = 99
            self.assertTrue(any(row["status"] == "corrupt" for row in verify_active_components(root)))

    def test_mixed_historical_band_layouts_keep_native_values_and_separate_stores(self):
        import zarr
        with tempfile.TemporaryDirectory(dir=self.run_dir) as tmp:
            root = Path(tmp)
            four = self.ingest(root, "2020-01", self.raster_bytes())
            five = self.ingest(root, "2020-02", self.raster_bytes(1200, count=5, dtype="uint16"))
            self.assertEqual(four["grid_id"], five["grid_id"])
            self.assertNotEqual(four["store_path"], five["store_path"])
            self.assertEqual(zarr.open_group(str(root / five["store_path"]), mode="r")
                             ["image"]["band_1"][1, 0, 0], 1200)
            self.assertTrue(all(row["status"] == "verified" for row in verify_active_components(root)))

    def test_source_checksum_failure_leaves_no_commit(self):
        with tempfile.TemporaryDirectory(dir=self.run_dir) as tmp:
            root = Path(tmp)
            data = self.raster_bytes()
            entry = {"path": "mosaic/572-1019.tif", "size": len(data), "digests": {"sha256": "0" * 64}}
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                ingest_raster(io.BytesIO(data), root=root, product=self.product("2026-01"),
                              component="image", manifest_entry=entry, chunk_size=8)
            self.assertEqual(active_components(root), [])

    def test_plot_quality_reads_committed_zarr_and_preserves_missing_month(self):
        with tempfile.TemporaryDirectory(dir=self.run_dir) as tmp:
            root = Path(tmp)
            self.ingest(root, "2026-01", self.raster_bytes())
            udm = self.udm_bytes()
            entry = {"path": "mosaic/572-1019_udm2.tif", "size": len(udm),
                     "digests": {"sha256": hashlib.sha256(udm).hexdigest()}}
            ingest_raster(io.BytesIO(udm), root=root, product=self.product("2026-01"),
                          component="udm2", manifest_entry=entry, chunk_size=8)
            self.ingest(root, "2026-02", self.raster_bytes())
            legacy_entry = dict(entry, path="mosaic/572-1019_ortho_udm.tif")
            ingest_raster(io.BytesIO(udm), root=root, product=self.product("2026-02"),
                          component="legacy_udm", manifest_entry=legacy_entry, chunk_size=8)
            plan = {"series_id": "SERIES", "memberships": [
                {"plot_id": "P1", "month": month, "mosaic_id": self.product(month)["mosaic_id"],
                 "quad_id": "572-1019"} for month in ("2026-01", "2026-02", "2026-03")]}
            polygons = root / "research.geojson"
            polygons.write_text(json.dumps({"type": "FeatureCollection", "features": [{
                "type": "Feature", "properties": {"plot_id": "P1"},
                "geometry": {"type": "Polygon", "coordinates": [[
                    [0.00001, 0.00001], [0.00018, 0.00001], [0.00018, 0.00018],
                    [0.00001, 0.00018], [0.00001, 0.00001]]]}}]}), encoding="utf-8")
            rows = audit_quad_plan(root=root, plan=plan, research_polygons=polygons,
                                   report=root / "qa" / "quality.csv")
            self.assertEqual([row["status"] for row in rows],
                             ["audited", "legacy_udm_no_udm2", "missing_image_or_udm2"])
            self.assertGreater(rows[0]["cloud_fraction"], 0)
            self.assertIsNone(rows[1]["cloud_fraction"])
            self.assertEqual(rows[2]["coverage_fraction"], 0.0)
            plan["memberships"].append({"plot_id": "P1", "month": "2026-01",
                                        "mosaic_id": "M_missing", "quad_id": "Q_missing"})
            incomplete = audit_quad_plan(root=root, plan=plan, research_polygons=polygons,
                                         report=root / "qa" / "quality_incomplete.csv")
            self.assertEqual(incomplete[0]["status"], "missing_image_or_udm2")
            self.assertGreater(incomplete[0]["quality_known_pixels"], 0)
            self.assertIsNone(incomplete[0]["cloud_fraction"])

    def test_one_month_order_ingests_and_resumes_without_local_tiff(self):
        image = self.raster_bytes()
        manifest_files = []
        responses = {}
        months = ("2026-01",)
        for month in months:
            mosaic_name = "monthly_" + month.replace("-", "_")
            path = f"{mosaic_name}/572-1019.tif"
            manifest_files.append({"path": path, "size": len(image),
                                   "digests": {"sha256": hashlib.sha256(image).hexdigest()}})
            responses["https://example.org/" + path] = image
        manifest = {"files": manifest_files}
        responses["https://example.org/manifest.json"] = json.dumps(manifest).encode()
        batch = {"batch_id": "pilot_1month", "products": [
            {"month": month, "mosaic_id": self.product(month)["mosaic_id"],
             "mosaic_name": "monthly_" + month.replace("-", "_"), "quad_ids": ["572-1019"]}
            for month in months], "quad_months": 1}

        class Client:
            posts = 0

            def json(self, method, url, body=None):
                if method == "POST":
                    self.posts += 1
                    self.request = body
                    return {"id": "order-one", "state": "queued"}
                results = [{"name": "order-one/manifest.json", "location": "https://example.org/manifest.json"}]
                results.extend({"name": "order-one/" + entry["path"],
                                "location": "https://example.org/" + entry["path"]}
                               for entry in manifest_files)
                return {"id": "order-one", "state": "success", "_links": {"results": results}}

        def open_url(url, timeout=None):
            return io.BytesIO(responses[url])

        with tempfile.TemporaryDirectory(dir=self.run_dir) as tmp:
            root = Path(tmp)
            client = Client()
            with patch("psgrits.quad_orders.urlopen", side_effect=open_url), \
                 patch("psgrits.cube.urlopen", side_effect=open_url):
                first = run_batch(client, batch=batch, series_id="SERIES", root=root)
                second = run_batch(client, batch=batch, series_id="SERIES", root=root)
            self.assertEqual(client.posts, 1)
            self.assertEqual(len(client.request["products"]), 1)
            self.assertNotIn("tools", client.request)
            self.assertEqual(first["counts"]["committed"], 1)
            self.assertEqual(second["counts"]["reused"], 1)
            self.assertEqual(len(active_components(root)), 1)
            self.assertEqual(completed_quad_months(root, "SERIES"),
                             {(self.product(month)["mosaic_id"], "572-1019") for month in months})
            (root / "orders" / batch["batch_id"] / "ingest_report.json").unlink()
            self.assertEqual(completed_quad_months(root, "SERIES"), set())
            self.assertEqual(list(root.rglob("*.tif")), [])

    def test_two_month_direct_fetch_reuses_full_quads_without_orders_or_tiffs(self):
        image = self.raster_bytes()

        class Response(io.BytesIO):
            def __init__(self):
                super().__init__(image)
                self.headers = {"Content-Length": str(len(image))}

        class Opener:
            def open(self, request, timeout):
                return Response()

        class Client:
            api_key = "fixture-key"
            opener = Opener()
            calls = 0

            def json(self, method, url, body=None):
                self.calls += 1
                return {"id": "572-1019", "bbox": [0, 0, 1, 1],
                        "_links": {"download": url + "/full"}}

        with tempfile.TemporaryDirectory(dir=self.run_dir) as tmp:
            root = Path(tmp)
            client = Client()
            for month in ("2026-01", "2026-02"):
                product = {**self.product(month), "mosaic_name": "global_monthly_" + month.replace("-", "_") + "_mosaic"}
                result = fetch_quad(client, product=product, root=root, chunk_size=8)
                self.assertEqual(result["status"], "committed")
                self.assertEqual(fetch_quad(client, product=product, root=root)["status"], "reused")
            self.assertEqual(client.calls, 2)
            self.assertEqual(len(active_components(root)), 2)
            self.assertEqual(len(completed_direct_quads(root, "SERIES")), 2)
            self.assertEqual(list(root.rglob("*.tif")), [])

    def test_known_http_400_receipt_can_retry_but_unknown_submission_cannot(self):
        class Client:
            posts = 0

            def json(self, method, url, body=None):
                if method == "POST":
                    self.posts += 1
                    if self.posts == 1:
                        raise PlanetAPIError(400, "/compute/ops/orders/v2", "invalid product")
                    return {"id": "accepted-order", "state": "queued"}
                return {"id": "accepted-order", "state": "success"}

        with tempfile.TemporaryDirectory(dir=self.run_dir) as tmp:
            folder = Path(tmp) / "batch"
            request = {"name": "one-batch", "products": []}
            client = Client()
            with self.assertRaises(PlanetAPIError):
                _order_ready(client, request, folder, 1, 1)
            receipt = json.loads((folder / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual((receipt["state"], receipt["http_status"], receipt["order_id"]),
                             ("rejected", 400, None))
            self.assertEqual(_order_ready(client, request, folder, 1, 1)["state"], "success")
            self.assertEqual(client.posts, 2)
            (folder / "receipt.json").write_text(json.dumps({"request": request,
                                                                "state": "submitting", "order_id": None}),
                                                       encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "outcome unknown"):
                _order_ready(client, request, folder, 1, 1)
            self.assertEqual(client.posts, 2)
            self.assertEqual(_order_ready(client, request, folder, 1, 1,
                                          acknowledge_http_400=True)["state"], "success")
            self.assertEqual(client.posts, 3)

    def test_api_validation_detail_is_visible_without_key_or_urls(self):
        secret = "private-test-key"
        body = json.dumps({"message": "invalid multi-mosaic request", "error_hint":
                           f"check https://example.org/download?token={secret}"}).encode()

        class Opener:
            def open(self, request, timeout):
                raise HTTPError(request.full_url, 400, "bad request", {}, io.BytesIO(body))

        client = PlanetClient(secret)
        client.opener = Opener()
        with self.assertRaises(PlanetAPIError) as raised:
            client.json("POST", "https://api.planet.com/compute/ops/orders/v2", {"name": "trial"})
        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("invalid multi-mosaic request", str(raised.exception))
        self.assertNotIn(secret, str(raised.exception))
        self.assertNotIn("https://example.org", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
