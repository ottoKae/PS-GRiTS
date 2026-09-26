import csv
import io
import json
import tempfile
import unittest
from contextlib import nullcontext
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import pyarrow.parquet as pq
import rasterio
from affine import Affine

from psgrits.resource_guard import BudgetExceeded, TransferBudget
from psgrits.scene_archive import SceneArchive, build_plan
from psgrits.scene_index import publish_snapshot
from psgrits.scene_orders import fetch_plan
from psgrits.scene_products import TRANSFORM_ENCODING, grid_identity, pixel_xy
from psgrits.scene_quality import audit_observation, load_research_polygons
from psgrits.scene_reader import read_scene_window, resolve_scene_assets
from psgrits.scene_verify import verify_plan


def write_csv(path: Path, rows: list[dict]):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def tiff_bytes(count: int, transform: Affine, *, quality: bool = False) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "asset.tif"
        data = np.stack([np.full((8, 9), index + 1, dtype="uint16") for index in range(count)])
        if quality:
            data = np.zeros((8, 8, 9), dtype="uint8")
            data[0], data[6] = 1, 100
        with rasterio.open(path, "w", driver="GTiff", width=9, height=8, count=count,
                           dtype=data.dtype, crs="EPSG:32617", transform=transform) as target:
            target.write(data)
        return path.read_bytes()


class SceneArchiveTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.root = self.folder / "archive"
        self.aois = self.folder / "aois.geojson"
        self.windows = self.folder / "windows.csv"
        self.aois.write_text(json.dumps({"type": "FeatureCollection", "features": [{
            "type": "Feature", "properties": {"plot_id": "p1", "aoi_id": "a1"},
            "geometry": {"type": "Polygon", "coordinates": [[
                [-79.0, -1.0], [-78.99, -1.0], [-78.99, -0.99], [-79.0, -0.99], [-79.0, -1.0]
            ]]}}]}), encoding="utf-8")
        write_csv(self.windows, [{"window_id": "w1", "plot_id": "p1", "source_kind": "scenes",
                                  "start_date": "2025-01-01", "end_date": "2025-01-31",
                                  "event_id": "e1"}])

    def tearDown(self):
        self.temp.cleanup()

    def candidates(self, path: Path, selected: tuple[bool, bool]):
        rows = []
        for index, scene in enumerate(("scene-1", "scene-2")):
            rows.append({"candidate_id": f"c{index}", "window_ids": "w1", "plot_id": "p1",
                         "aoi_id": "a1", "source_kind": "scenes", "source_id": scene,
                         "mosaic_name": "", "acquired_utc": f"2025-01-{10 + index:02d}T10:00:00Z",
                         "period_start": "", "period_end": "", "footprint_overlap": "intersects",
                         "scene_cloud_cover": "0.2", "assets_available": "yes",
                         "download_permission": "yes", "selected": str(selected[index]).lower(),
                         "selection_reason": "fixture"})
        write_csv(path, rows)

    def build(self, candidates: Path):
        return build_plan(candidates=candidates, windows=self.windows, aois=self.aois, root=self.root,
                          profile="sr8", budget_bytes=2**20, max_asset_bytes=2**18,
                          min_free_gib=0)[0]

    def test_plan_scoped_selection_and_completion_share_one_archive(self):
        all_candidates, one_candidate = self.folder / "all.csv", self.folder / "one.csv"
        self.candidates(all_candidates, (True, True))
        self.candidates(one_candidate, (True, False))
        plan_a, plan_b = self.build(all_candidates), self.build(one_candidate)
        self.assertEqual(plan_a["candidate_snapshot_id"], plan_b["candidate_snapshot_id"])
        self.assertNotEqual(plan_a["plan_id"], plan_b["plan_id"])

        archive = SceneArchive(self.root)
        budget = TransferBudget(self.root, canary_id="fixture", budget_bytes=2**20)
        transform = Affine(3, 0.2, 500000, 0.1, -3, 9900000)
        payloads = {
            "image": (tiff_bytes(8, transform), "scene-1_8b_sr.tif", "ortho_analytic_8b_sr"),
            "quality": (tiff_bytes(8, transform, quality=True), "scene-1_udm2.tif", "ortho_udm2"),
            "xml": (b"<root/>", "scene-1.xml", "ortho_analytic_8b_xml"),
            "metadata": (json.dumps({"id": "scene-1", "properties": {
                "acquired": "2025-01-10T10:00:00Z", "cloud_cover": 0.2}}).encode(),
                         "scene-1.json", None),
        }
        roles = {}
        for role, (payload, name, asset_type) in payloads.items():
            obj = archive.receive_object(io.BytesIO(payload), budget=budget, source_key=role,
                                         original_filename=name, media_type="image/tiff" if role in
                                         {"image", "quality"} else "application/json",
                                         expected_size=len(payload), expected_sha256=None,
                                         max_asset_bytes=2**18, min_free_gib=0)
            asset = archive.register_asset(scene_id="scene-1", role=role, asset_type=asset_type,
                                           processing={"extent_mode": "full_scene"}, object_record=obj,
                                           original_filename=name, media_type=None, profile="sr8")
            roles[role] = asset["asset_id"]
        archive.commit_observation(scene_id="scene-1", profile="sr8",
                                   processing={"extent_mode": "full_scene"}, roles=roles)
        snapshot = publish_snapshot(archive)
        self.assertFalse(archive.status(plan_a["plan_id"])["complete"])
        self.assertTrue(archive.status(plan_b["plan_id"])["complete"])
        windows = pq.read_table(snapshot / "windows.parquet").to_pylist()
        by_plan = {row["plan_id"]: row for row in windows}
        self.assertEqual(by_plan[plan_a["plan_id"]]["selected_scene_count"], 2)
        self.assertEqual(by_plan[plan_b["plan_id"]]["selected_scene_count"], 1)
        self.assertEqual(by_plan[plan_a["plan_id"]]["status"], "partial")
        self.assertEqual(by_plan[plan_b["plan_id"]]["status"], "complete")
        next_batch = fetch_plan(None, archive=archive, plan=plan_a, max_items=1,
                                poll_seconds=1, max_wait_seconds=1, execute=False)
        self.assertEqual(next_batch["scene_ids"], ["scene-2"])
        resolved = resolve_scene_assets(self.root, "p1", "2025-01-01T00:00:00Z",
                                        "2025-02-01T00:00:00Z", plan_id=plan_b["plan_id"],
                                        input_id=plan_b["input_id"],
                                        geometry_version=plan_b["source_hashes"]["aois"][:16])
        self.assertEqual([row["scene_key"] for row in resolved], ["PSScene:scene-1"])
        image_id = roles["image"]
        corners = [pixel_xy(tuple(transform)[:6], row, col) for row, col in
                   ((0, 0), (0, 9), (8, 9), (8, 0), (0, 0))]
        values, window = read_scene_window(
            self.root, image_id, {"type": "Polygon", "coordinates": [corners]}, [1],
            geometry_crs="EPSG:32617")
        self.assertEqual(values.shape, (1, 8, 9))
        self.assertTrue(np.all(values == 1))
        self.assertEqual(window["transform_encoding"], TRANSFORM_ENCODING)
        indexed = [row for row in pq.read_table(snapshot / "assets.parquet").to_pylist()
                   if row["asset_id"] == image_id][0]
        self.assertEqual(indexed["transform"], list(tuple(transform)[:6]))
        quality = audit_observation(
            archive=archive, input_id=plan_b["input_id"], plot_id="p1",
            geometry_version=plan_b["source_hashes"]["aois"][:16], observation=resolved[0],
            geometry={"type": "Polygon", "coordinates": [corners]},
            geometry_crs="EPSG:32617")
        self.assertEqual((quality["requested_pixels"], quality["observed_pixels"],
                          quality["classified_pixels"]), (72, 72, 72))
        self.assertTrue(quality["image_committed"])
        self.assertTrue(quality["udm2_present"])
        self.assertEqual(quality["udm_version"], "UDM2")
        quality_snapshot = publish_snapshot(archive)
        self.assertEqual(pq.read_table(quality_snapshot / "quality.parquet").num_rows, 1)
        self.assertTrue(verify_plan(archive, plan_b["plan_id"])["accepted"])

    def test_request_submission_and_order_instances_are_not_overwritten(self):
        candidates = self.folder / "one.csv"
        self.candidates(candidates, (True, False))
        plan = self.build(candidates)
        archive = SceneArchive(self.root)
        request_hash = archive.record_request(plan["plan_id"], {"source_type": "scenes", "products": []})
        first = archive.start_submission(plan["plan_id"], request_hash, reason="first")
        second = archive.start_submission(plan["plan_id"], request_hash, reason="revision")
        archive.record_order(first, {"id": "order-1", "state": "running"}, local_status="waiting")
        archive.record_order(second, {"id": "order-2", "state": "success"}, local_status="verified")
        archive.record_manifest("order-1", {"files": [{"path": "first"}]})
        archive.record_manifest("order-2", {"files": [{"path": "second"}]})
        base = self.root / "orders" / request_hash
        self.assertTrue((base / "submissions" / f"{first}.json").exists())
        self.assertTrue((base / "submissions" / f"{second}.json").exists())
        self.assertEqual(json.loads((base / "deliveries" / "order-1" / "manifest.json").read_text())["files"][0]["path"], "first")
        self.assertEqual(json.loads((base / "deliveries" / "order-2" / "manifest.json").read_text())["files"][0]["path"], "second")

    def test_submission_claim_reuses_one_instance_for_the_same_request(self):
        candidates = self.folder / "one.csv"
        self.candidates(candidates, (True, False))
        plan = self.build(candidates)
        archive = SceneArchive(self.root)
        request_hash = archive.record_request(plan["plan_id"], {"source_type": "scenes", "products": []})
        first, first_created = archive.claim_submission(plan["plan_id"], request_hash, reason="batch")
        second, second_created = archive.claim_submission(plan["plan_id"], request_hash, reason="batch")
        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(first["submission_id"], second["submission_id"])

    def test_affine_encoding_roundtrip_includes_rotation_and_pixel_center(self):
        affine = (3.0, 0.2, 500000.0, 0.1, -3.0, 9900000.0)
        self.assertEqual(pixel_xy(affine, 0, 0), (500000.0, 9900000.0))
        self.assertEqual(pixel_xy(affine, 0, 0, center=True),
                         (500001.6, 9899998.55))
        self.assertEqual(grid_identity("EPSG:32617", affine, 9, 8),
                         grid_identity("EPSG:32617", Affine(*affine), 9, 8))
        self.assertEqual(TRANSFORM_ENCODING, "affine_a_b_c_d_e_f")

    def test_research_polygon_loader_accepts_interior_rings(self):
        path = self.folder / "polygon_with_hole.geojson"
        outer = [[-79, -1], [-78, -1], [-78, 0], [-79, 0], [-79, -1]]
        hole = [[-78.8, -0.8], [-78.2, -0.8], [-78.2, -0.2], [-78.8, -0.2], [-78.8, -0.8]]
        path.write_text(json.dumps({"type": "FeatureCollection", "features": [{
            "type": "Feature", "properties": {"plot_id": "p1"},
            "geometry": {"type": "Polygon", "coordinates": [outer, hole]}}]}), encoding="utf-8")
        self.assertEqual(len(load_research_polygons(path)["p1"]["geometry"]["coordinates"]), 2)

    def test_scene_receive_guard_counts_failures_restart_and_unknown_boundary(self):
        archive = SceneArchive(self.root)
        budget = TransferBudget(self.root, canary_id="guard", budget_bytes=20)
        with self.assertRaises(BudgetExceeded):
            archive.receive_object(io.BytesIO(b"x" * 11), budget=budget, source_key="known-too-large",
                                   original_filename="x.json", media_type="application/json",
                                   expected_size=11, expected_sha256=None, max_asset_bytes=10)
        failing = io.BytesIO(b"12345")
        with self.assertRaises(RuntimeError):
            archive.receive_object(failing, budget=budget, source_key="short",
                                   original_filename="x.xml", media_type="application/xml",
                                   expected_size=7, expected_sha256=None, max_asset_bytes=10)
        restarted = TransferBudget(self.root, canary_id="guard", budget_bytes=20)
        self.assertEqual(restarted.used_bytes(), 5)
        with self.assertRaises(BudgetExceeded):
            archive.receive_object(io.BytesIO(b"a" * 10), budget=restarted, source_key="unknown-boundary",
                                   original_filename="x.json", media_type="application/json",
                                   expected_size=None, expected_sha256=None, max_asset_bytes=10)
        self.assertEqual(restarted.used_bytes(), 15)
        obj = archive.receive_object(io.BytesIO(b"ok"), budget=restarted, source_key="json",
                                     original_filename="item.json", media_type="application/json",
                                     expected_size=2, expected_sha256=None, max_asset_bytes=4)
        self.assertEqual(obj["size_bytes"], 2)
        self.assertEqual(restarted.used_bytes(), 17)
        with patch("psgrits.scene_archive.ensure_free_space", side_effect=OSError("disk reserve")):
            with self.assertRaises(OSError):
                archive.receive_object(io.BytesIO(b"z"), budget=restarted, source_key="disk",
                                       original_filename="z.xml", media_type="application/xml",
                                       expected_size=1, expected_sha256=None, max_asset_bytes=1)
        self.assertEqual(restarted.used_bytes(), 17)

    def test_transfer_budgets_are_isolated_by_frozen_identity(self):
        first = TransferBudget(self.root, canary_id="plan-a", budget_bytes=10)
        attempt = first.reserve("asset-a", 8)
        first.record(attempt, 6)
        first.finish(attempt, state="failed", reason="fixture")
        second = TransferBudget(self.root, canary_id="plan-b", budget_bytes=10)
        self.assertEqual(first.used_bytes(), 6)
        self.assertEqual(second.used_bytes(), 0)
        second_attempt = second.reserve("asset-b", 10)
        second.record(second_attempt, 10)
        second.finish(second_attempt, state="committed")
        self.assertEqual(second.used_bytes(), 10)

    def test_received_bytes_survive_write_or_accounting_failure(self):
        archive = SceneArchive(self.root)
        original_open = Path.open
        writer = Mock()
        writer.__enter__ = Mock(return_value=writer)
        writer.__exit__ = Mock(return_value=False)
        writer.write.side_effect = OSError("fixture disk write failure")

        def fail_write(path, *args, **kwargs):
            if path.name == "asset.part" and args == ("wb",):
                return writer
            return original_open(path, *args, **kwargs)

        for failure in ("write", "accounting", "partial_read"):
            with self.subTest(failure=failure):
                budget = TransferBudget(self.root, canary_id=failure, budget_bytes=8)
                stream = io.BytesIO(b"1234")
                if failure == "partial_read":
                    stream = Mock(read=Mock(side_effect=IncompleteRead(b"1234")))
                with (patch.object(Path, "open", fail_write) if failure == "write" else nullcontext()), (
                        patch.object(budget, "record", side_effect=OSError("fixture ledger failure"))
                        if failure == "accounting" else nullcontext()):
                    with self.assertRaises((OSError, IncompleteRead)):
                        archive.receive_object(stream, budget=budget, source_key=failure,
                                               original_filename="x.json", media_type=None,
                                               expected_size=8, expected_sha256=None, max_asset_bytes=8)
                if failure != "partial_read":
                    self.assertEqual(stream.tell(), 4)
                restarted = TransferBudget(self.root, canary_id=failure, budget_bytes=8)
                self.assertEqual(restarted.used_bytes(), 8 if failure == "accounting" else 4)
                attempt = restarted.report()["attempts"][0]
                self.assertEqual(attempt["state"], "active" if failure == "accounting" else "failed")
                self.assertEqual(attempt["released_bytes"], 0 if failure == "accounting" else 4)
        self.assertFalse(list((self.root / "objects").glob("*/*")))

    def test_registration_and_commit_require_profile_asset_types(self):
        from test_scene_cube_plan import add_observation

        archive = SceneArchive(self.root)
        for profile, role, asset_type in (("sr8", "image", "ortho_analytic_8b"),
                                           ("sr4", "image", "ortho_analytic_8b_sr"),
                                           ("visual", "image", "ortho_analytic_4b_sr"),
                                           ("sr8", "quality", "ortho_udm"),
                                           ("sr8", "xml", "ortho_analytic_4b_xml"),
                                           ("sr8", "metadata", "invented_metadata")):
            with self.subTest(profile=profile, role=role):
                with self.assertRaisesRegex(ValueError, "asset type mismatch"):
                    archive.register_asset(scene_id="scene-1", role=role, asset_type=asset_type,
                                           profile=profile, processing={"extent_mode": "full_scene"},
                                           object_record={}, original_filename="unused", media_type=None)
        add_observation(archive, "scene-1")
        with archive.connect() as db:
            roles = {row["role"]: row["asset_id"] for row in db.execute("SELECT * FROM assets")}
            db.execute("UPDATE assets SET asset_type='ortho_analytic_8b' WHERE role='image'")
        with self.assertRaisesRegex(ValueError, "sr8 image asset type mismatch"):
            archive.commit_observation(scene_id="scene-1", profile="sr8",
                                       processing={"extent_mode": "full_scene"}, roles=roles)

    def test_mismatched_roles_or_processing_cannot_replace_active_observation(self):
        from test_scene_cube_plan import add_observation

        archive = SceneArchive(self.root)
        original = add_observation(archive, "scene-1")
        with archive.connect() as db:
            roles = {row["role"]: row["asset_id"] for row in db.execute("SELECT * FROM assets")}
        swapped = {**roles, "image": roles["quality"], "quality": roles["image"]}
        for supplied, processing, error in (
                (swapped, {"extent_mode": "full_scene"}, "mismatched asset role"),
                (roles, {"extent_mode": "clip"}, "processing identity")):
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error):
                    archive.commit_observation(scene_id="scene-1", profile="sr8",
                                               processing=processing, roles=supplied)
                with archive.connect() as db:
                    self.assertEqual([row[0] for row in db.execute(
                        "SELECT observation_id FROM active_observations")], [original])
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
