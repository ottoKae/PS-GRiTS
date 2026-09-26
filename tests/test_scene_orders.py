import copy
import csv
import hashlib
import io
import json
import tempfile
import threading
import unittest
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request
from urllib.request import urlopen
from unittest.mock import Mock, patch

import numpy as np
import rasterio
from affine import Affine

from psgrits.core import PlanetAPIError, _SafeRedirect
from psgrits.resource_guard import BudgetExceeded, TransferBudget
from psgrits.scene_archive import SceneArchive, build_plan
from psgrits.scene_orders import fetch_plan


def csv_file(path: Path, rows: list[dict]):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def raster_bytes(count: int) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "source.tif"
        data = np.stack([np.full((6, 7), index + 1, dtype="uint16") for index in range(count)])
        with rasterio.open(path, "w", driver="GTiff", width=7, height=6, count=count,
                           dtype="uint16", crs="EPSG:32617",
                           transform=Affine(3, 0, 500000, 0, -3, 9900000)) as target:
            target.write(data)
        return path.read_bytes()


class _Response(io.BytesIO):
    def __init__(self, value: bytes):
        super().__init__(value)
        self.headers = {"Content-Length": str(len(value))}


class _InterruptedResponse(_Response):
    def __init__(self, value: bytes):
        super().__init__(value)
        self.first = True

    def read(self, size=-1):
        if self.first:
            self.first = False
            return super().read(min(3, size))
        raise OSError("simulated interrupted body")


class _DeliveryClient:
    api_key = ""

    def __init__(self, payloads: dict[str, bytes], manifest: dict):
        self.payloads = payloads
        self.manifest = manifest
        self.posts = 0
        self.gets = 0
        self.expired = True
        self.interrupt_xml = True

    def _order(self, image_location: str):
        results = [{"name": "manifest.json", "location": "https://local/manifest",
                    "size": len(self.payloads["manifest"])}]
        for entry in self.manifest["files"]:
            name = entry["path"]
            location = "https://local/" + name
            if name.endswith("8b_sr.tif"):
                location = image_location
            results.append({"name": name, "location": location})
        return {"id": "order-1", "state": "success", "_links": {"results": results}}

    def json(self, method, url, body=None):
        if method == "GET" and url.endswith("/assets"):
            return {"ortho_analytic_8b_sr": {}, "ortho_udm2": {}, "ortho_analytic_8b_xml": {}}
        if method == "POST":
            self.posts += 1
            return self._order("https://local/image-expired")
        self.gets += 1
        return self._order("https://local/files/scene-1_8b_sr.tif")

    def open_download(self, url):
        if url.endswith("image-expired") and self.expired:
            self.expired = False
            raise PlanetAPIError(403, "/expired", "signed link expired")
        key = url.removeprefix("https://local/")
        if key.endswith(".xml") and self.interrupt_xml:
            self.interrupt_xml = False
            return _InterruptedResponse(self.payloads[key])
        return _Response(self.payloads[key])


class _UnknownPostClient:
    api_key = ""

    def __init__(self):
        self.posts = 0

    def json(self, method, url, body=None):
        if method == "GET" and url.endswith("/assets"):
            return {"ortho_analytic_8b_sr": {}, "ortho_udm2": {}, "ortho_analytic_8b_xml": {}}
        if method == "POST":
            self.posts += 1
            raise RuntimeError("connection lost after POST")
        raise AssertionError("No GET expected")


class _WaitingClient:
    api_key = ""

    def __init__(self):
        self.posts = 0
        self.gets = 0

    def json(self, method, url, body=None):
        if method == "GET" and url.endswith("/assets"):
            return {"ortho_analytic_8b_sr": {}, "ortho_udm2": {}, "ortho_analytic_8b_xml": {}}
        if method == "POST":
            self.posts += 1
        else:
            self.gets += 1
        return {"id": "order-wait", "state": "running", "_links": {"results": []}}


class _LocalHandler(BaseHTTPRequestHandler):
    payloads = {"/known": b"abcd", "/unknown": b"abc", "/boundary": b"abcd"}

    def do_GET(self):
        payload = self.payloads[self.path]
        self.send_response(200)
        if self.path == "/known":
            self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


class SceneOrderTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.root = self.folder / "archive"
        aois = self.folder / "aois.geojson"
        windows = self.folder / "windows.csv"
        candidates = self.folder / "candidates.csv"
        aois.write_text(json.dumps({"type": "FeatureCollection", "features": [{
            "type": "Feature", "properties": {"plot_id": "p1", "aoi_id": "a1"},
            "geometry": {"type": "Polygon", "coordinates": [[
                [-79, -1], [-78.9, -1], [-78.9, -0.9], [-79, -0.9], [-79, -1]
            ]]}}]}), encoding="utf-8")
        csv_file(windows, [{"window_id": "w1", "plot_id": "p1", "source_kind": "scenes",
                            "start_date": "2025-01-01", "end_date": "2025-01-31"}])
        csv_file(candidates, [{"candidate_id": "c1", "window_ids": "w1", "plot_id": "p1",
                               "aoi_id": "a1", "source_kind": "scenes", "source_id": "scene-1",
                               "selected": "true", "selection_reason": "fixture"}])
        self.plan = build_plan(candidates=candidates, windows=windows, aois=aois, root=self.root,
                               profile="sr8", budget_bytes=4 * 2**20, max_asset_bytes=2**20,
                               min_free_gib=0)[0]

    def tearDown(self):
        self.temp.cleanup()

    def test_redirect_to_delivery_host_removes_api_authorization(self):
        source = Request("https://api.planet.com/file", headers={"Authorization": "api-key secret"})
        redirected = _SafeRedirect().redirect_request(
            source, None, 302, "Found", Message(), "https://delivery.example/file")
        self.assertNotIn("Authorization", redirected.headers)
        self.assertNotIn("Authorization", redirected.unredirected_hdrs)

    def test_batch_delivery_refreshes_link_without_second_post_and_commits_four_roles(self):
        image, quality = raster_bytes(8), raster_bytes(8)
        xml = b"<root/>"
        metadata = json.dumps({"id": "scene-1", "properties": {
            "acquired": "2025-01-10T10:00:00Z"}}).encode()
        raw = {"files/scene-1_8b_sr.tif": image, "files/scene-1_udm2.tif": quality,
               "files/scene-1.xml": xml, "files/scene-1.json": metadata}
        files = []
        types = (("files/scene-1_8b_sr.tif", "ortho_analytic_8b_sr", "image/tiff"),
                 ("files/scene-1_udm2.tif", "ortho_udm2", "image/tiff"),
                 ("files/scene-1.xml", "ortho_analytic_8b_xml", "application/xml"),
                 ("files/scene-1.json", None, "application/json"))
        for path, asset_type, media_type in types:
            annotations = {"planet/item_id": "scene-1"}
            if asset_type:
                annotations["planet/asset_type"] = asset_type
            digests = ({"md5": hashlib.md5(raw[path]).hexdigest()} if path.endswith(".xml") else
                       {"sha256": hashlib.sha256(raw[path]).hexdigest()})
            files.append({"path": path, "size": len(raw[path]), "media_type": media_type,
                          "digests": digests,
                          "annotations": annotations})
        manifest = {"files": files}
        payloads = {**raw, "manifest": json.dumps(manifest).encode()}
        client = _DeliveryClient(payloads, manifest)
        result = fetch_plan(client, archive=SceneArchive(self.root), plan=self.plan, max_items=1,
                            poll_seconds=1, max_wait_seconds=1, execute=True)
        self.assertEqual(client.posts, 1)
        self.assertGreaterEqual(client.gets, 1)
        self.assertEqual(result["observations"], 1)
        self.assertEqual(result["objects"], 4)
        self.assertEqual(result["budget"]["attempts"][-3]["state"], "failed")
        self.assertTrue(SceneArchive(self.root).status(self.plan["plan_id"])["complete"])
        request_root = self.root / "orders" / result["request_hash"]
        self.assertTrue((request_root / "deliveries" / "order-1" / "delivery_map.parquet").is_file())

    def test_unknown_post_is_persistent_and_never_reposted(self):
        client = _UnknownPostClient()
        archive = SceneArchive(self.root)
        with self.assertRaises(RuntimeError):
            fetch_plan(client, archive=archive, plan=self.plan, max_items=1,
                       poll_seconds=1, max_wait_seconds=1, execute=True)
        self.assertEqual(client.posts, 1)
        with self.assertRaisesRegex(RuntimeError, "reconcile"):
            fetch_plan(client, archive=archive, plan=self.plan, max_items=1,
                       poll_seconds=1, max_wait_seconds=1, execute=True)
        self.assertEqual(client.posts, 1)
        with archive.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM submissions").fetchone()[0], "post_unknown")

    def test_changed_plan_is_rejected_before_any_request(self):
        archive, client = SceneArchive(self.root), Mock()
        for field, value in (("selected_scene_ids", ["outside-frozen-plan"]),
                             ("profile", "visual"),
                             ("budget", {**self.plan["budget"], "hard_source_byte_upper_bound": 1})):
            with self.subTest(field=field):
                plan = copy.deepcopy(self.plan)
                plan[field] = value
                with self.assertRaisesRegex(ValueError, "registered archive plan"):
                    fetch_plan(client, archive=archive, plan=plan, max_items=1,
                               poll_seconds=1, max_wait_seconds=1, execute=True)
        with patch.object(archive, "plan", return_value=plan):
            with self.assertRaisesRegex(ValueError, "content hash"):
                fetch_plan(client, archive=archive, plan=plan, max_items=1,
                           poll_seconds=1, max_wait_seconds=1, execute=True)
        client.json.assert_not_called()
        client.open_download.assert_not_called()

    def test_wait_timeout_resumes_bound_order_without_second_post(self):
        client = _WaitingClient()
        archive = SceneArchive(self.root)
        with self.assertRaises(TimeoutError):
            fetch_plan(client, archive=archive, plan=self.plan, max_items=1,
                       poll_seconds=1, max_wait_seconds=0, execute=True)
        self.assertEqual(client.posts, 1)
        with self.assertRaises(TimeoutError):
            fetch_plan(client, archive=archive, plan=self.plan, max_items=1,
                       poll_seconds=1, max_wait_seconds=0, execute=True)
        self.assertEqual(client.posts, 1)
        with archive.connect() as db:
            order = db.execute("SELECT * FROM orders WHERE order_id='order-wait'").fetchone()
        self.assertEqual(order["local_status"], "wait_deferred")

    def test_real_local_http_stream_uses_same_bounded_part_path(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _LocalHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            archive = SceneArchive(self.root)
            budget = TransferBudget(self.root, canary_id="http", budget_bytes=20)
            base = f"http://127.0.0.1:{server.server_port}"
            with urlopen(base + "/known") as response:
                first = archive.receive_object(response, budget=budget, source_key="known",
                                               original_filename="known.json", media_type="application/json",
                                               expected_size=4, expected_sha256=None,
                                               max_asset_bytes=4, min_free_gib=0)
            self.assertEqual(first["size_bytes"], 4)
            with urlopen(base + "/unknown") as response:
                second = archive.receive_object(response, budget=budget, source_key="unknown",
                                                original_filename="unknown.xml", media_type="application/xml",
                                                expected_size=None, expected_sha256=None,
                                                max_asset_bytes=4, min_free_gib=0)
            self.assertEqual(second["size_bytes"], 3)
            with urlopen(base + "/boundary") as response:
                with self.assertRaises(BudgetExceeded):
                    archive.receive_object(response, budget=budget, source_key="boundary",
                                           original_filename="boundary.json", media_type="application/json",
                                           expected_size=None, expected_sha256=None,
                                           max_asset_bytes=4, min_free_gib=0)
            self.assertEqual(budget.used_bytes(), 11)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
