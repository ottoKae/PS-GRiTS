import hashlib
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from psgrits.basemap_archive import records
from psgrits.basemap_download import _receive, fetch_basemap
from psgrits.cube import _digest
from psgrits.cli import main
from psgrits.resource_guard import BudgetExceeded, TransferBudget


class Response(io.BytesIO):
    def __init__(self, payload, length=True):
        super().__init__(payload)
        self.headers = {"Content-Length": str(len(payload))} if length else {}


class Client:
    def __init__(self, payload):
        self.payload, self.downloads = payload, 0

    def json(self, method, url):
        assert method == "GET" and "/quads/quad" in url
        return {"id": "quad", "_links": {"download": "https://example.invalid/source?token=private"}}

    def open_download(self, url):
        self.downloads += 1
        return Response(self.payload)


class BasemapDownloadTest(unittest.TestCase):
    def test_cli_catalog_plan_preview_execute_and_verify(self):
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", width=4, height=4, count=5, dtype="uint16",
                             crs="EPSG:4326", transform=from_origin(0, 1, .25, .25)) as source:
                source.write(np.ones((5, 4, 4), dtype="uint16"))
            payload = memory.read()
        class Provider(Client):
            def json(self, method, url, body=None):
                if "/quads/?" in url:
                    return {"items": [{"id": "quad", "bbox": [0, 0, 1, 1]}]}
                if "/quads/quad" in url:
                    return super().json(method, url)
                return {"id": "mosaic", "name": "provider-custom", "interval": "custom cadence"}
        with tempfile.TemporaryDirectory() as folder:
            root, provider = Path(folder) / "archive", Provider(payload)
            aois = Path(folder) / "aois.geojson"
            aois.write_text(json.dumps({"type": "FeatureCollection", "features": [{
                "type": "Feature", "properties": {"plot_id": "plot"},
                "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}}]}))
            def run(args):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(main(args), 0)
                return output.getvalue()
            with patch("psgrits.cli._client", return_value=provider), patch("psgrits.basemap_download.ensure_free_space"):
                found = json.loads(run(["basemap-catalog", "--aois", str(aois), "--mosaic-id", "mosaic",
                                        "--select-all", "--output", str(root)]))
                planned = json.loads(run(["basemap-plan", "--candidates", found["candidates"],
                                          "--output", str(root), "--budget-gib", "0.01",
                                          "--max-asset-mib", "1", "--min-free-gib", "1", "--chunk-size", "4"]))
                command = ["basemap-fetch", "--plan", planned["plan"], "--output", str(root)]
                run(command)
                self.assertEqual(provider.downloads, 0)
                run(command + ["--execute"])
                run(command + ["--execute"])
                self.assertEqual(provider.downloads, 1)
                report = root / "qa" / "verify.json"
                run(["basemap-verify", "--output", str(root), "--report", str(report)])
                self.assertEqual(json.loads(report.read_text())["verified"], 1)
                self.assertEqual(json.loads(run(["basemap-status", "--output", str(root)]))["observations"], 1)

    def test_frozen_plan_resume_and_product_isolation(self):
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", width=8, height=8, count=9, dtype="uint16",
                             crs="EPSG:32617", transform=from_origin(0, 24, 3, 3)) as source:
                source.write(np.arange(9 * 64, dtype="uint16").reshape(9, 8, 8))
            payload = memory.read()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            budget = TransferBudget(root, canary_id="plan", budget_bytes=len(payload) * 3)
            client = Client(payload)
            product = {"product_id": "sr8_quarterly", "series_id": "series", "mosaic_id": "mosaic",
                       "quad_id": "quad", "cadence": "quarterly", "source_first_acquired": "2025-01-01"}
            options = dict(root=root, plan_id="plan", budget=budget, max_asset_bytes=len(payload) * 2,
                           min_free_gib=1, chunk_size=8)
            with patch("psgrits.basemap_download.ensure_free_space"):
                first = fetch_basemap(client, product=product, **options)
                second = fetch_basemap(client, product=product, **options)
                other = fetch_basemap(client, product={**product, "product_id": "another_product"}, **options)
            self.assertEqual(client.downloads, 2)
            self.assertEqual(second["status"], "reused")
            self.assertEqual(first["source_sha256"], hashlib.sha256(payload).hexdigest())
            self.assertNotEqual(first["store_path"], other["store_path"])
            self.assertEqual(len(records(root)), 2)
            self.assertEqual(budget.used_bytes(), len(payload) * 2)
            self.assertFalse(list((root / "incoming").glob("*.part")))
            self.assertNotIn("token=", "".join(p.read_text() for p in root.rglob("*.json")))
            binding = root / "plans" / "plan" / "bindings" / f"{_digest(product)}.json"
            row = json.loads(binding.read_text())
            row["representation_id"] = other["representation_id"]
            binding.write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError, "different product"):
                fetch_basemap(client, product=product, **options)
            row["representation_id"] = "missing"
            binding.write_text(json.dumps(row))
            with self.assertRaisesRegex(RuntimeError, "Pinned"):
                fetch_basemap(client, product=product, **options)

    def test_refresh_preserves_old_plan_and_cleans_committed_source(self):
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", width=4, height=4, count=3, dtype="uint8",
                             crs="EPSG:4326", transform=from_origin(0, 1, .25, .25)) as source:
                source.write(np.ones((3, 4, 4), dtype="uint8"))
            payload = memory.read()
        with tempfile.TemporaryDirectory() as folder:
            root, client = Path(folder), Client(payload)
            product = {"product_id": "visual", "mosaic_id": "mosaic", "quad_id": "quad"}
            options = dict(root=root, product=product, max_asset_bytes=len(payload) * 2,
                           min_free_gib=1, chunk_size=4)
            old = TransferBudget(root, canary_id="old", budget_bytes=len(payload) * 2)
            new = TransferBudget(root, canary_id="new", budget_bytes=len(payload) * 3)
            with patch("psgrits.basemap_download.ensure_free_space"):
                first = fetch_basemap(client, plan_id="old", budget=old, **options)
                # Simulate a process exit after archive commit, before binding/cleanup.
                key = _digest(product)
                binding = root / "plans" / "old" / "bindings" / f"{key}.json"
                binding.unlink()
                part = root / "incoming" / f"{key}.tif.part"
                ready = root / "incoming" / f"{key}.json"
                part.write_bytes(payload)
                ready.write_text(json.dumps({"product_hash": key, "source_bytes": len(payload),
                                             "source_sha256": first["source_sha256"]}))
                reused = fetch_basemap(client, plan_id="old", budget=old, **options)
                self.assertEqual(reused["representation_id"], first["representation_id"])
                self.assertFalse(part.exists())
                self.assertFalse(ready.exists())
                # A byte revision with unchanged catalogue fields needs explicit refresh.
                client.payload = payload + b"provider revision"
                revised = fetch_basemap(client, plan_id="new", budget=new, refresh=True, **options)
                pinned_old = fetch_basemap(client, plan_id="old", budget=old, **options)
                pinned_new = fetch_basemap(client, plan_id="new", budget=new, refresh=True, **options)
            self.assertEqual(client.downloads, 2)
            self.assertNotEqual(first["representation_id"], revised["representation_id"])
            self.assertEqual(pinned_old["representation_id"], first["representation_id"])
            self.assertEqual(pinned_new["representation_id"], revised["representation_id"])
            self.assertEqual(len(records(root)), 2)

    def test_killed_transfer_reservation_stays_charged(self):
        with tempfile.TemporaryDirectory() as folder:
            budget = TransferBudget(Path(folder), canary_id="interrupted", budget_bytes=100)
            attempt = budget.reserve("quad", 80)
            budget.record(attempt, 20)
            budget.recover_source("quad")
            report = budget.report()
            self.assertEqual(report["used_or_reserved_bytes"], 80)
            self.assertEqual(report["attempts"][0]["state"], "failed")
            self.assertEqual(report["attempts"][0]["released_bytes"], 0)
            with self.assertRaises(BudgetExceeded):
                budget.reserve("quad", 21)

    def test_receive_limits_account_bytes_and_disk_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            budget = TransferBudget(root, canary_id="receive", budget_bytes=6)
            path = root / "source.part"
            kwargs = dict(budget=budget, source_key="quad", max_asset_bytes=4, min_free_gib=1)
            with patch("psgrits.basemap_download.ensure_free_space"):
                with self.assertRaises(BudgetExceeded):
                    _receive(Response(b"abcd", length=False), path, **kwargs)
                self.assertEqual(budget.used_bytes(), 4)
                with self.assertRaises(BudgetExceeded):
                    _receive(Response(b"abc"), path, **kwargs)
                self.assertEqual(budget.used_bytes(), 4)
                result = _receive(Response(b"ab"), path, **kwargs)
                self.assertEqual(result["source_bytes"], 2)
                self.assertEqual(budget.used_bytes(), 6)
            fresh = TransferBudget(root, canary_id="disk", budget_bytes=10)
            with patch("psgrits.basemap_download.ensure_free_space", side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    _receive(Response(b"abc"), path, **{**kwargs, "budget": fresh})
            self.assertEqual(fresh.used_bytes(), 0)


if __name__ == "__main__":
    unittest.main()
