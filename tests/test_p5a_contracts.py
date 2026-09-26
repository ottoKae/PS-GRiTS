import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.error import HTTPError
from email.message import Message

import numpy as np
import rasterio

from psgrits.b0_archive import ingest_bytes, read_rgba, resolve_active, verify_active_representations
from psgrits.core import PlanetAPIError, PlanetClient, retry_after_seconds
from psgrits.direct_quads import _read_bounded, fetch_quad
from psgrits.resource_guard import BudgetExceeded, TransferBudget, ensure_free_space


SERIES = "series"


def visual_tiff(data: np.ndarray, quality: int) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "source.tif"
        profile = {
            "driver": "GTiff", "dtype": "uint8", "width": data.shape[2],
            "height": data.shape[1], "count": 4, "crs": "EPSG:3857",
            "transform": rasterio.transform.from_origin(100, 200, 1, 1),
            "tiled": True, "blockxsize": 512, "blockysize": 512,
            "compress": "JPEG", "interleave": "band", "JPEG_QUALITY": quality,
        }
        with rasterio.open(path, "w", **profile) as dst:
            dst.write(data)
        return path.read_bytes()


def product(month: str, mosaic: str) -> dict:
    return {"series_id": SERIES, "mosaic_id": mosaic, "quad_id": "q-1", "month": month}


class _FailThenSuccessOpener:
    def __init__(self):
        self.calls = 0

    def open(self, request, timeout=90):
        self.calls += 1
        if self.calls == 1:
            headers = Message()
            headers["Retry-After"] = "0"
            raise HTTPError(request.full_url, 429, "rate", headers, None)
        return type("Response", (), {"__enter__": lambda self: self,
                                     "__exit__": lambda self, *args: None,
                                     "read": lambda self: b"{}"})()


class _DownloadResponse(io.BytesIO):
    def __init__(self, payload: bytes):
        super().__init__(payload)
        self.headers = {"Content-Length": str(len(payload))}


class _DownloadClient:
    api_key = ""

    def __init__(self, payload: bytes):
        self.payload = payload

    def json(self, method, url):
        return {"id": "q-1", "bbox": [], "percent_covered": 100,
                "_links": {"download": "https://local.invalid/q.tif"}}

    def open_download(self, url):
        return _DownloadResponse(self.payload)


class P5aContractTest(unittest.TestCase):
    def test_exhausted_unknown_size_reservation_preserves_blocked_audit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            budget = TransferBudget(root, canary_id="exhausted", budget_bytes=1)
            attempt, allowance = budget.reserve_up_to("first", 1)
            budget.record(attempt, allowance)
            budget.finish(attempt, state="committed")
            with self.assertRaises(BudgetExceeded):
                budget.reserve_up_to("second", 1)
            report = TransferBudget(root, canary_id="exhausted", budget_bytes=1).report()
            self.assertEqual(report["used_or_reserved_bytes"], 1)
            self.assertEqual([row["state"] for row in report["attempts"]], ["committed", "blocked"])
            self.assertEqual(report["attempts"][-1]["source_key"], "second")

    def test_budget_survives_restart_and_counts_failed_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            budget = TransferBudget(root, canary_id="c", budget_bytes=10)
            attempt = budget.reserve("source-a", 8)
            budget.record(attempt, 3)
            restarted = TransferBudget(root, canary_id="c", budget_bytes=10)
            with self.assertRaises(BudgetExceeded):
                restarted.reserve("source-b", 3)
            budget.finish(attempt, state="failed", reason="fixture")
            self.assertEqual(restarted.used_bytes(), 3)
            report = restarted.report()
            self.assertEqual(report["attempts"][0]["received_bytes"], 3)

    def test_direct_path_commits_budget_and_does_not_overread_unknown_length(self):
        data = np.stack([np.full((1024, 1024), value, dtype="uint8")
                         for value in (30, 80, 130, 255)])
        payload = visual_tiff(data, 90)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            budget = TransferBudget(root, canary_id="direct", budget_bytes=len(payload) + 1)
            result = fetch_quad(_DownloadClient(payload), product=product("2025-01", "m1"),
                                root=root, max_asset_bytes=len(payload) + 1,
                                min_free_gib=1, budget=budget, archive_format="b0")
            self.assertEqual(result["status"], "committed")
            self.assertEqual(budget.report()["used_or_reserved_bytes"], len(payload))
            stream = io.BytesIO(b"0123456789x")
            with self.assertRaises(ValueError):
                _read_bounded(stream, None, 10)
            self.assertEqual(stream.tell(), 10)
            with self.assertRaises(OSError):
                ensure_free_space(root, reserve_gib=10**9)

    def test_actual_pixel_revision_keeps_old_snapshot_and_other_month(self):
        y, x = np.mgrid[:1024, :1024]
        data = np.stack([((x * 3 + y * 2 + value) % 256).astype("uint8")
                         for value in (0, 50, 100, 255)])
        changed = data.copy()
        changed[:, :512, :512] = ((changed[:, :512, :512].astype("uint16") + 80) % 256).astype("uint8")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base_payload = visual_tiff(data, 90)
            revised_payload = visual_tiff(changed, 75)
            ingest_bytes(base_payload, source_label="base", root=root, product=product("2025-01", "m1"),
                         expected_sha256=hashlib.sha256(base_payload).hexdigest(), shard_edge=1024)
            ingest_bytes(base_payload, source_label="base-feb", root=root, product=product("2025-02", "m1"),
                         expected_sha256=hashlib.sha256(base_payload).hexdigest(), shard_edge=1024)
            old = resolve_active(root, series_id=SERIES, quad_id="q-1", month="2025-01",
                                 layout_id="b0_c512_s1024")
            feb = resolve_active(root, series_id=SERIES, quad_id="q-1", month="2025-02",
                                 layout_id="b0_c512_s1024")
            old_values = read_rgba(root, old, 0, 0, 512, 512)
            feb_values = read_rgba(root, feb, 0, 0, 512, 512)
            ingest_bytes(revised_payload, source_label="revision", root=root,
                         product=product("2025-01", "m2"),
                         expected_sha256=hashlib.sha256(revised_payload).hexdigest(), shard_edge=1024)
            new = resolve_active(root, series_id=SERIES, quad_id="q-1", month="2025-01",
                                 layout_id="b0_c512_s1024")
            self.assertNotEqual(old["representation_id"], new["representation_id"])
            self.assertTrue(np.any(read_rgba(root, new, 0, 0, 512, 512) != old_values))
            self.assertTrue(np.array_equal(read_rgba(root, old, 0, 0, 512, 512), old_values))
            self.assertTrue(np.array_equal(read_rgba(root, feb, 0, 0, 512, 512), feb_values))
            sys.path.insert(0, str(Path(__file__).parents[1] / "tooling"))
            import preview_zarr
            output = root / "preview.png"
            with patch.object(sys, "argv", ["preview_zarr", "--root", str(root),
                                             "--resolve-active", "--series-id", SERIES,
                                             "--quad-id", "q-1", "--month", "2025-01",
                                             "--output", str(output), "--max-size", "64"]):
                self.assertEqual(preview_zarr.main(), 0)
            sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(sidecar["representation_id"], new["representation_id"])

    def test_legal_different_jpeg_tables_are_isolated(self):
        y, x = np.mgrid[:1024, :1024]
        data = np.stack([((x * 5 + y * 7 + value) % 256).astype("uint8")
                         for value in (0, 30, 90, 255)])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first, second = visual_tiff(data, 75), visual_tiff(data, 90)
            ingest_bytes(first, source_label="q75", root=root, product=product("2025-03", "m3"),
                         expected_sha256=hashlib.sha256(first).hexdigest(), shard_edge=1024)
            ingest_bytes(second, source_label="q90", root=root, product=product("2025-04", "m4"),
                         expected_sha256=hashlib.sha256(second).hexdigest(), shard_edge=1024)
            manifests = list((root / "provenance").glob("*.json"))
            profiles = [json.loads(path.read_text(encoding="utf-8"))["profile"] for path in manifests]
            self.assertEqual(len({profile["jpegtables_sha256"] for profile in profiles}), 2)
            self.assertTrue(all(row["status"] == "verified" for row in verify_active_representations(root)))

    def test_retry_after_and_auth_errors_are_classified(self):
        self.assertEqual(retry_after_seconds("3"), 3.0)
        client = PlanetClient("key")
        client.opener = _FailThenSuccessOpener()
        with patch("psgrits.core.time.sleep") as sleep:
            result = client.json("GET", "https://api.planet.com/test")
        self.assertEqual(result, {})
        self.assertEqual(client.opener.calls, 2)
        sleep.assert_called_once_with(0.0)
        headers = Message()
        with patch.object(client.opener, "open", side_effect=HTTPError(
                "https://api.planet.com/test", 401, "auth", headers, None)):
            with self.assertRaises(PlanetAPIError) as error:
                client.json("GET", "https://api.planet.com/test")
        self.assertEqual(error.exception.status_code, 401)

    def test_quality_report_has_independent_image_and_udm2_fields(self):
        from psgrits.quad_quality import FIELDS
        self.assertTrue({"image_committed", "image_integrity_status", "udm2_present",
                         "quality_reason", "expected_quad_count", "committed_quad_count",
                         "quality_quad_count"}.issubset(FIELDS))


if __name__ == "__main__":
    unittest.main()
