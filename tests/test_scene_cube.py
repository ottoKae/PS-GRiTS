import csv
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import rasterio
import zarr
from affine import Affine
from rasterio.warp import transform_geom

from psgrits.resource_guard import TransferBudget
from psgrits.scene_archive import SceneArchive, build_plan, file_sha256
from psgrits.scene_cube import ingest_plan, publish_index, records, verify_archive
from psgrits.scene_cube_plan import build_cube_plan, validate_cube_plan
from psgrits.scene_cube_reader import CubeReader
from psgrits.scene_index import publish_snapshot
from psgrits.scene_products import digest


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def make_archive(folder: Path) -> dict:
    """Two actual, same-day SR8 TIFF deliveries in a complete frozen source archive."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    affine = Affine(3, 0, 500000, 0, -3, 1000000)
    geometry = {"type": "Polygon", "coordinates": [[
        affine * point for point in ((0, 0), (6, 0), (6, 6), (0, 6), (0, 0))]]}
    aois, windows, candidates = (folder / name for name in ("aois.geojson", "windows.csv", "candidates.csv"))
    aois.write_text(json.dumps({"type": "FeatureCollection", "features": [{
        "type": "Feature", "properties": {"plot_id": "plot", "aoi_id": "aoi"},
        "geometry": transform_geom("EPSG:32617", "EPSG:4326", geometry)}]}), encoding="utf-8")
    _write_csv(windows, [{"window_id": "window", "plot_id": "plot", "source_kind": "scenes",
                          "start_date": "2025-01-10", "end_date": "2025-01-10", "event_id": "event"}])
    _write_csv(candidates, [{"candidate_id": f"candidate-{index}", "window_ids": "window",
                             "plot_id": "plot", "source_kind": "scenes", "source_id": f"scene-{index}",
                             "selected": "true"} for index in range(2)])
    source_plan, _ = build_plan(candidates=candidates, windows=windows, aois=aois, root=folder / "raw",
                                profile="sr8", budget_bytes=32 << 20, max_asset_bytes=2 << 20, min_free_gib=0)
    archive = SceneArchive(folder / "raw")
    budget = TransferBudget(archive.root, canary_id="cube-fixture", budget_bytes=32 << 20)
    image_data, udm_data = {}, {}
    for index in range(2):
        scene = f"scene-{index}"
        image = np.arange(8 * 6 * 6, dtype="uint16").reshape(8, 6, 6) + index * 100
        image[:, :3, :3] = 0
        image[0, -1, -1] = 65535
        udm = np.zeros((8, 6, 6), dtype="uint8")
        udm[0], udm[6] = 1, 100
        udm[0, :3, :3], udm[2, :3, :3] = 0, 1  # entire known-shadow chunk is not clear
        udm[7, -1, -1] = 1  # blackfill is not classified coverage
        image_data[f"PSScene:{scene}"], udm_data[f"PSScene:{scene}"] = image, udm
        files = {}
        for role, data in (("image", image), ("quality", udm)):
            path = folder / f"{scene}-{role}.tif"
            with rasterio.open(path, "w", driver="GTiff", width=6, height=6, count=8,
                               dtype=data.dtype, crs="EPSG:32617", transform=affine,
                               nodata=65535 if role == "image" else 0) as target:
                target.write(data)
            files[role] = (path.read_bytes(), path.name, "image/tiff",
                           "ortho_analytic_8b_sr" if role == "image" else "ortho_udm2")
        files["xml"] = (b"<root/>", scene + ".xml", "application/xml", "ortho_analytic_8b_xml")
        files["metadata"] = (json.dumps({"id": scene, "properties": {
            "acquired": f"2025-01-10T10:00:0{index}Z", "instrument": "PSB.SD"}}).encode(),
                              scene + ".json", "application/json", None)
        roles = {}
        for role, (payload, filename, media_type, asset_type) in files.items():
            obj = archive.receive_object(io.BytesIO(payload), budget=budget, source_key=f"{scene}/{role}",
                                         original_filename=filename, media_type=media_type,
                                         expected_size=len(payload), expected_sha256=None,
                                         max_asset_bytes=2 << 20, min_free_gib=0)
            asset = archive.register_asset(scene_id=scene, role=role, asset_type=asset_type,
                                           processing={"extent_mode": "full_scene"}, object_record=obj,
                                           original_filename=filename, media_type=media_type, profile="sr8")
            roles[role] = asset["asset_id"]
        archive.commit_observation(scene_id=scene, profile="sr8",
                                   processing={"extent_mode": "full_scene"}, roles=roles)
    snapshot = publish_snapshot(archive)
    return {"archive": archive, "source_plan": source_plan, "snapshot": snapshot,
            "grid_spec": {"kind": "explicit", "crs": "EPSG:32617", "transform": list(affine)[:6],
                          "width": 6, "height": 6}, "image_data": image_data, "udm_data": udm_data}


class SceneCubeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.fixture = make_archive(self.folder)
        self.source = self.fixture["archive"].root
        self.output = self.folder / "derived"
        self.plan = self.make_plan()

    def tearDown(self):
        self.temp.cleanup()

    def make_plan(self, *, grid=None, output=None):
        return build_cube_plan(source_root=self.source, root=output or self.output,
                               source_plan_id=self.fixture["source_plan"]["plan_id"],
                               snapshot=self.fixture["snapshot"].name,
                               grid_spec=grid or self.fixture["grid_spec"], chunk_size=3,
                               max_output_bytes=10 << 20, max_slices=10, min_free_gib=0)[0]

    def build(self, **kwargs):
        return ingest_plan(self.plan, source_root=self.source, root=self.output, **kwargs)

    def query(self, record):
        return dict(cube_product_id=record["cube_product_id"], target_grid_id=record["target_grid_id"],
                    start="2025-01-10T00:00:00Z", end="2025-01-11T00:00:00Z",
                    source_plan_id=self.fixture["source_plan"]["plan_id"], plot_id="plot")

    def test_committed_pixels_masks_coords_same_day_index_and_idempotence(self):
        result = self.build()
        self.assertEqual(result["orders_submitted"], 0)
        self.assertEqual([row["status"] for row in result["slices"]], ["committed", "committed"])
        indexed = records(self.output)
        self.assertEqual(len({row["store_path"] for row in indexed}), 2)
        self.assertEqual(len({row["source_observation_id"] for row in indexed}), 2)
        for record in indexed:
            group = zarr.open_group(str(self.output / record["store_path"]), mode="r")
            image = self.fixture["image_data"][record["scene_key"]]
            self.assertEqual(group["image"].shape, (1, 8, 6, 6))
            self.assertEqual(group["image"].metadata.dimension_names, ("observation", "band", "y", "x"))
            np.testing.assert_array_equal(group["image"][0], image)
            np.testing.assert_array_equal(group["band_valid"][0], image != 65535)
            np.testing.assert_array_equal(group["udm"][0], self.fixture["udm_data"][record["scene_key"]])
            self.assertTrue(group["quality_known"][0, 0, 0])
            self.assertFalse(group["clear"][0, 0, 0])
            self.assertFalse(group["quality_known"][0, -1, -1])
            self.assertTrue(group["band_valid"][0, 0, 1, 1])
            self.assertEqual(group["image"][0, 0, 1, 1], 0)
            np.testing.assert_array_equal(group["x"][:], 500001.5 + np.arange(6) * 3)
            np.testing.assert_array_equal(group["y"][:], 999998.5 - np.arange(6) * 3)
        table = pq.read_table(self.output / "index" / "snapshots" / result["snapshot"] / "slices.parquet")
        self.assertEqual(table.schema.field("acquired_utc").type, pa.timestamp("us", tz="UTC"))
        epoch_us = int(datetime(2025, 1, 10, 10, tzinfo=timezone.utc).timestamp()) * 1000000
        self.assertEqual(set(table["acquired_utc"].cast(pa.int64()).to_pylist()), {epoch_us, epoch_us + 1000000})
        reader = CubeReader(self.output)
        read = reader.read_window(**self.query(indexed[0]), window=(0, 0, 6, 6), bands=[1, 8])
        self.assertEqual(read["values"].shape, (2, 2, 6, 6))
        self.assertTrue(read["values"].mask[:, :, :3, :3].all())
        self.assertEqual(read["unit_mode"], "dn")
        points = reader.read_points(**self.query(indexed[0]), points=[(500004.5, 999995.5),
                                    (500010.5, 999989.5)], point_crs="EPSG:32617", bands=[1, 8],
                                    quality_policy="observed")
        self.assertTrue((points["values"][:, :, 0] == 0).all())
        self.assertFalse(points["values"].mask[:, :, 0].any())
        self.assertEqual(points["values"].shape, (2, 2, 2))
        for slot, row in enumerate(points["records"]):
            source_values = self.fixture["image_data"][row["scene_key"]]
            np.testing.assert_array_equal(points["values"][slot, :, 1], source_values[[0, 7], 3, 3])
        from psgrits.cli import main
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(["scene-cube-point", "--output", str(self.output),
                         "--product-id", indexed[0]["cube_product_id"], "--grid-id", indexed[0]["target_grid_id"],
                         "--start", "2025-01-10T00:00:00Z", "--end", "2025-01-11T00:00:00Z",
                         "--x", "500004.5", "--y", "999995.5", "--point-crs", "EPSG:32617", "--bands", "1"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["values"], [[[None]], [[None]]])
        self.assertEqual(json.loads(output.getvalue())["valid"], [[[False]], [[False]]])
        second = self.build()
        self.assertEqual(second["snapshot"], result["snapshot"])
        self.assertEqual({row["status"] for row in second["slices"]}, {"reused"})
        self.assertTrue(verify_archive(self.output)["accepted"])

    def test_missing_all_zero_chunk_is_corruption_not_an_implicit_fill(self):
        self.build()
        record = records(self.output)[0]
        store = self.output / record["store_path"]
        group = zarr.open_group(str(store), mode="r")
        self.assertFalse(group["clear"][0, :3, :3].any())
        chunk = store / "clear" / "c" / "0" / "0" / "0"
        self.assertTrue(chunk.is_file())
        chunk.unlink()
        report = verify_archive(self.output)
        self.assertFalse(report["accepted"])
        self.assertTrue(any(row["status"] == "corrupt" for row in report["slices"]))
        with self.assertRaisesRegex(ValueError, "Missing/corrupt cube chunk"):
            CubeReader(self.output).read_window(**self.query(record), window=(0, 0, 1, 1), bands=[1])
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.build()

    def test_source_sha_mutation_is_rejected_before_any_commit(self):
        source = self.plan["sources"][self.plan["slices"][0]["source_observation_id"]]
        path = self.source / source["assets"]["image"]["relative_path"]
        with path.open("r+b") as stream:
            stream.seek(-1, 2)
            original = stream.read(1)
            stream.seek(-1, 2)
            stream.write(bytes([original[0] ^ 1]))
        with self.assertRaisesRegex(ValueError, "Source asset changed"):
            self.build()
        self.assertEqual(records(self.output), [])

    def test_rehashed_acquisition_forgery_cannot_override_the_source_snapshot(self):
        changed = json.loads(json.dumps(self.plan))
        source = next(iter(changed["sources"].values()))
        source["acquired_utc"] = "2025-01-11T10:00:00Z"
        changed["plan_id"] = digest({key: value for key, value in changed.items()
                                      if key not in {"plan_id", "created_utc"}})
        self.assertEqual(changed["slices"], self.plan["slices"])
        validate_cube_plan(changed)
        with self.assertRaisesRegex(ValueError, "Source observation differs from the pinned snapshot"):
            ingest_plan(changed, source_root=self.source, root=self.output)
        self.assertEqual(records(self.output), [])
        self.assertFalse((self.output / "index" / "CURRENT.json").exists())

    def test_rehashed_membership_and_source_plan_forgery_is_rejected_before_publication(self):
        for mutation in ("plot", "member_source_plan", "source_plan", "slice", "missing", "duplicate"):
            with self.subTest(mutation=mutation):
                changed = json.loads(json.dumps(self.plan))
                member = changed["memberships"][0]
                if mutation == "plot":
                    member["plot_id"] = "not-in-frozen-source"
                elif mutation == "member_source_plan":
                    member["source_plan_id"] = "f" * 20
                elif mutation == "source_plan":
                    changed["source_plan_id"] = "f" * 20
                elif mutation == "slice":
                    member["slice_id"] = next(item["slice_id"] for item in changed["slices"]
                                               if item["slice_id"] != member["slice_id"])
                elif mutation == "missing":
                    changed["memberships"].pop()
                else:
                    changed["memberships"].append(dict(member))
                changed["plan_id"] = digest({key: value for key, value in changed.items()
                                              if key not in {"plan_id", "created_utc"}})
                validate_cube_plan(changed)
                with self.assertRaisesRegex(ValueError, "frozen source|frozen snapshot"):
                    ingest_plan(changed, source_root=self.source, root=self.output)
                self.assertEqual(records(self.output), [])
                self.assertFalse((self.output / "index" / "CURRENT.json").exists())

    def test_same_grid_different_verified_basemap_references_read_together(self):
        from psgrits.basemap_archive import ingest_basemap
        observations = sorted(self.plan["sources"])
        image = self.plan["sources"][observations[0]]["assets"]["image"]
        source_path = self.source / image["relative_path"]
        basemap = self.folder / "basemap"
        output = self.folder / "reference-cubes"
        for index, observation in enumerate(observations):
            reference = ingest_basemap(source_path, root=basemap,
                                       product={"product_id": f"p{index}", "mosaic_id": f"m{index}", "quad_id": "q"},
                                       expected_sha256=file_sha256(source_path), chunk_size=3)
            plan, _ = build_cube_plan(source_root=self.source, root=output,
                                     source_plan_id=self.fixture["source_plan"]["plan_id"], grid_spec=None,
                                     basemap_root=basemap, basemap_representation_id=reference["representation_id"],
                                     observation_ids=[observation], chunk_size=3, min_free_gib=0)
            ingest_plan(plan, source_root=self.source, root=output)
        rows = records(output)
        self.assertEqual(len({row["cube_product_id"] for row in rows}), 1)
        reader = CubeReader(output)
        query = self.query(rows[0])
        result = reader.read_window(**query, window=(0, 0, 6, 6), bands=[1], quality_policy="observed")
        self.assertEqual(result["values"].shape, (2, 1, 6, 6))
        for index, record in enumerate(result["records"]):
            np.testing.assert_array_equal(result["values"].data[index, 0],
                                          self.fixture["image_data"][record["scene_key"]][0])
        points = reader.read_points(**query, points=[(500004.5, 999995.5)], point_crs="EPSG:32617",
                                    bands=[1], quality_policy="observed")
        self.assertEqual(points["values"].shape, (2, 1, 1))

    def test_block_space_reservation_failure_cleans_staging_and_rebuilds(self):
        plan = json.loads(json.dumps(self.plan))
        plan["budget"]["min_free_gib"] = 1
        plan["plan_id"] = digest({key: value for key, value in plan.items()
                                   if key not in {"plan_id", "created_utc"}})
        reserve = 1 << 30
        calls = 0

        def disk_space(path):
            nonlocal calls
            calls += 1
            # Initialization passes; the first raster block must reserve its own bytes.
            free = reserve + ((1 << 20) if calls <= 2 else 32768)
            return SimpleNamespace(total=reserve * 2, used=0, free=free)

        with patch("psgrits.scene_cube.shutil.disk_usage", side_effect=disk_space):
            with self.assertRaisesRegex(OSError, "Insufficient free disk"):
                ingest_plan(plan, source_root=self.source, root=self.output)
        self.assertGreaterEqual(calls, 3)
        self.assertEqual(records(self.output), [])
        self.assertFalse((self.output / "index" / "CURRENT.json").exists())
        self.assertEqual(list((self.output / ".staging").glob("*")), [])
        self.assertEqual(list((self.output / "cubes").rglob("*.zarr")), [])
        healthy = SimpleNamespace(total=reserve * 2, used=0, free=reserve + (16 << 20))
        with patch("psgrits.scene_cube.shutil.disk_usage", return_value=healthy):
            resumed = ingest_plan(plan, source_root=self.source, root=self.output)
        self.assertEqual({row["status"] for row in resumed["slices"]}, {"committed"})
        self.assertTrue(verify_archive(self.output)["accepted"])

    def test_unlogged_final_segment_is_recovered_without_rewarping(self):
        self.build(max_slices=1)
        original = records(self.output)[0]
        with closing(sqlite3.connect(self.output / "scene-cube.sqlite")) as db:
            with db:
                db.execute("DELETE FROM memberships")
                db.execute("DELETE FROM slices")
        with patch("psgrits.scene_cube._write_segment", side_effect=AssertionError("unexpected rewarp")):
            resumed = self.build(max_slices=1)
        self.assertEqual(resumed["slices"][0]["status"], "recovered")
        self.assertEqual(records(self.output)[0], original)
        self.assertTrue(verify_archive(self.output)["accepted"])

    def test_failed_publication_keeps_old_snapshot_and_can_be_republished(self):
        first = self.build(max_slices=1)
        pointer = self.output / "index" / "CURRENT.json"
        old_pointer = pointer.read_bytes()
        with patch("psgrits.scene_cube.publish_index", side_effect=OSError("simulated publication failure")):
            with self.assertRaisesRegex(OSError, "publication failure"):
                self.build()
        self.assertEqual(pointer.read_bytes(), old_pointer)
        self.assertEqual(len(records(self.output)), 2)
        old_path = self.output / "index" / "snapshots" / first["snapshot"] / "slices.parquet"
        self.assertEqual(pq.read_table(old_path).num_rows, 1)
        self.assertFalse(verify_archive(self.output)["accepted"])
        new_snapshot = publish_index(self.output)
        self.assertEqual(pq.read_table(new_snapshot / "slices.parquet").num_rows, 2)
        self.assertEqual(pq.read_table(old_path).num_rows, 1)
        self.assertTrue(verify_archive(self.output)["accepted"])
        with (new_snapshot / "slices.parquet").open("ab") as stream:
            stream.write(b"corrupt-index")
        report = verify_archive(self.output)
        self.assertFalse(report["accepted"])
        self.assertEqual(report["index"]["status"], "corrupt_or_stale")

    def test_different_grid_has_separate_products_and_segments(self):
        self.build()
        first_records = records(self.output)
        shifted = {**self.fixture["grid_spec"], "transform": [3, 0, 500001.5, 0, -3, 1000000]}
        second_plan = self.make_plan(grid=shifted)
        ingest_plan(second_plan, source_root=self.source, root=self.output)
        all_records = records(self.output)
        self.assertEqual(len(all_records), 4)
        self.assertEqual(len({row["target_grid_id"] for row in all_records}), 2)
        self.assertEqual(len({row["cube_product_id"] for row in all_records}), 2)
        self.assertTrue(all(row in all_records for row in first_records))
        self.assertTrue(verify_archive(self.output)["accepted"])


if __name__ == "__main__":
    unittest.main()
