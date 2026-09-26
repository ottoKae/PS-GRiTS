"""Reader contracts over real Parquet/Zarr bytes; writer integration is tested separately."""

import hashlib
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import zarr

from psgrits import scene_cube
from psgrits.scene_archive import file_sha256
from psgrits.scene_cube_reader import CubeReader


class SceneCubeReaderTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        scene_cube._check_root(self.root, create=True)
        self.grid = {"crs": "EPSG:32617", "transform": [3, 0, 500000, 0, -3, 1000000],
                     "width": 4, "height": 4}
        self.metadata = {}
        self.rows = [self.make_segment("one", 0, "2025-01-02T06:00:00+00:00"),
                     self.make_segment("two", 1000, "2025-01-02T12:00:00+00:00")]
        self.publish(self.rows, "first")
        # Isolate index/query/batching behavior from the writer's deeper segment contract.
        # Chunk verification is deliberately NOT mocked: real missing/corrupt bytes must fail.
        opener = patch.object(scene_cube, "_open_segment", side_effect=self.open_segment)
        opener.start()
        self.addCleanup(opener.stop)
        self.query = dict(cube_product_id="product", target_grid_id="grid",
                          start="2025-01-02T00:00:00Z", end="2025-01-03T00:00:00Z")

    def make_segment(self, identity, offset, acquired, *, grid=None, observation=None, raster=None):
        relative = f"cubes/product/grid/{identity}.zarr"
        path = self.root / relative
        group = zarr.open_group(str(path), mode="w", zarr_format=3)
        values = (np.arange(8 * 4 * 4).reshape(1, 8, 4, 4) + offset).astype("uint16")
        values[0, 0] = 0  # A real, fully written all-zero chunk is a valid measurement.
        valid = np.ones(values.shape, dtype=bool)
        valid[0, 7, 0, 0] = False
        known, clear = np.ones((1, 4, 4), dtype=bool), np.ones((1, 4, 4), dtype=bool)
        known[0, 0, 1], clear[0, 1, 1] = False, False
        if raster is not None:
            values, valid, known, clear = raster
        grid = grid or self.grid
        arrays = {}
        for name, data in (("image", values), ("band_valid", valid), ("quality_known", known), ("clear", clear)):
            chunks = (1, 1, 2, 2) if data.ndim == 4 else (1, 2, 2)
            group.create_array(name, data=data, chunks=chunks, config={"write_empty_chunks": True})
            arrays[name] = {"shape": list(data.shape), "chunks": list(chunks), "dtype": str(data.dtype),
                            "spatial": True}
        metadata = {"grid": grid, "arrays": arrays,
                    "files": {file.relative_to(path).as_posix(): file_sha256(file)
                              for file in path.rglob("*") if file.is_file()}}
        content = json.dumps(metadata).encode()
        path.joinpath("metadata.json").write_bytes(content)
        self.metadata[identity] = metadata
        row = {field: "test" for field in scene_cube.RECORD_STRINGS}
        row.update(slice_id=identity, source_observation_id=f"obs-{identity}", scene_key=f"scene-{identity}",
                   profile="sr8", cube_product_id="product", target_grid_id="grid", grid_family_id="family",
                   tile_id="tile", store_path=relative, metadata_sha256=hashlib.sha256(content).hexdigest(),
                   source_image_sha256="0" * 64, source_archive_id="source",
                   acquired_utc=datetime.fromisoformat(acquired), source_plan_ids=["plan-A", "plan-B"],
                   plot_ids=["plot-X", "plot-Y"], membership_keys=['["plan-A","plot-X"]', '["plan-B","plot-Y"]'])
        if observation is not None:
            row.update(source_observation_id=observation, scene_key=f"scene-{observation}",
                       target_grid_id=grid["target_grid_id"], grid_family_id=grid["grid_family_id"], tile_id=grid["tile_id"])
        return row

    def neighborhood_fixture(self, *, missing=(), contract_version=None):
        from psgrits.scene_cube_plan import _grid, normalize_grid_spec

        # Negative tile addresses near a normal UTM location exercise both axes.
        spec = normalize_grid_spec({"kind": "utm", "crs": "EPSG:32617", "resolution": 3,
                                    "tile_size": 4, "origin": [500000, 1000000],
                                    **({"grid_contract_version": contract_version} if contract_version else {})})
        central = _grid(spec, -1, -1)
        rows, references = [], {}
        for observation, offset in (("source-A", 0), ("source-B", 2000)):
            values = np.arange(8 * 12 * 12, dtype="uint16").reshape(1, 8, 12, 12) + offset
            valid = np.ones(values.shape, dtype=bool)
            valid[0, 0, 4, 4] = False
            known, clear = np.ones((1, 12, 12), dtype=bool), np.ones((1, 12, 12), dtype=bool)
            known[0, 3, 3:9], clear[0, 7, 7] = False, False
            references[observation] = (values, valid, known, clear)
            for row_offset, tile_y in enumerate((0, -1, -2)):
                for col_offset, tile_x in enumerate((-2, -1, 0)):
                    target = _grid(spec, tile_x, tile_y)
                    if (observation, target["tile_id"]) in missing:
                        continue
                    spatial = (slice(row_offset * 4, row_offset * 4 + 4),
                               slice(col_offset * 4, col_offset * 4 + 4))
                    raster = tuple(array[(..., *spatial)] for array in references[observation])
                    rows.append(self.make_segment(f"{observation}-{tile_x}_{tile_y}", 0,
                                                   "2025-01-02T10:00:00Z", grid=target,
                                                   observation=observation, raster=raster))
        self.publish(rows, "neighborhood")
        query = {**self.query, "target_grid_id": central["target_grid_id"]}
        return query, central, references, rows

    def open_segment(self, root, row):
        path = root / row["store_path"]
        self.assertEqual(file_sha256(path / "metadata.json"), row["metadata_sha256"])
        return self.metadata[row["slice_id"]], zarr.open_group(str(path), mode="r")

    def publish(self, rows, generation):
        path = self.root / "index" / "snapshots" / generation
        path.mkdir(parents=True)
        pq.write_table(pa.Table.from_pylist(rows, schema=scene_cube.slices_schema()), path / "slices.parquet")
        manifest = {"format": "psgrits-scene-cube-index", "schema_version": 1,
                    "generation": generation, "rows": len(rows),
                    "parquet_sha256": file_sha256(path / "slices.parquet")}
        content = json.dumps(manifest).encode()
        path.joinpath("manifest.json").write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        path.joinpath("manifest.sha256").write_text(digest, encoding="ascii")
        self.root.joinpath("index", "CURRENT.json").write_text(json.dumps({
            "generation": generation, "manifest_sha256": digest}), encoding="utf-8")
        return path

    def test_raw_zero_dn_quality_policy_and_window_values(self):
        reader = CubeReader(self.root)
        result = reader.read_window(**self.query, window=(0, 0, 2, 2), bands=[1, 8])
        self.assertEqual(result["values"].shape, (2, 2, 2, 2))
        self.assertEqual(result["values"].dtype, np.dtype("uint16"))
        self.assertEqual(result["unit_mode"], "dn")
        self.assertEqual(result["values"][0, 0, 0, 0], 0)
        self.assertFalse(result["values"].mask[0, 0, 0, 0])
        self.assertTrue(result["values"].mask[0, 1, 0, 0])  # Band-specific invalidity.
        self.assertTrue(result["values"].mask[0, 0, 0, 1])  # Unknown quality.
        self.assertTrue(result["values"].mask[0, 0, 1, 1])  # Cloud.
        observed = reader.read_window(**self.query, window=(0, 0, 2, 2), bands=[1, 8], quality_policy="observed")
        self.assertFalse(observed["values"].mask[0, 0, 0, 1])
        self.assertEqual(observed["values"][1, 1, 1, 0], 1116)

    def test_query_utc_half_open_membership_and_revision_selection(self):
        reader = CubeReader(self.root)
        bounds = {**self.query, "start": "2025-01-02T14:00:00+08:00", "end": "2025-01-02T12:00:00Z"}
        self.assertEqual([row["slice_id"] for row in reader.query(**bounds)], ["one"])
        self.assertEqual(reader.query(**self.query, source_plan_id="plan-A", plot_id="plot-Y"), [])
        self.assertEqual(len(reader.query(**self.query, source_plan_id="plan-A", plot_id="plot-X")), 2)
        with self.assertRaisesRegex(ValueError, "timezone"):
            reader.query(**{**self.query, "start": "2025-01-01"})
        revised = {**self.rows[0], "slice_id": "revision", "source_observation_id": "obs-revised"}
        self.publish([*self.rows, revised], "revisions")
        new = CubeReader(self.root)
        with self.assertRaisesRegex(ValueError, "Multiple revisions"):
            new.query(**self.query)
        selected = new.query(**self.query, observation_ids=["obs-revised"])
        self.assertEqual(selected[0]["slice_id"], "revision")
        self.assertEqual(len(reader.query(**self.query)), 2)  # Existing reader retains its generation.

    def test_points_share_chunk_reads_and_reject_right_bottom_edges(self):
        reader = CubeReader(self.root)
        points = [(500001.5, 999998.5), (500004.5, 999998.5), (500010.5, 999989.5)]
        with patch.object(scene_cube, "_verify_chunks", wraps=scene_cube._verify_chunks) as verifier:
            result = reader.read_points(**self.query, points=points, point_crs="EPSG:32617",
                                        bands=[1, 8], quality_policy="observed")
        self.assertEqual(verifier.call_count, 4)  # 2 spatial chunks, 2 observations.
        self.assertEqual(result["values"].shape, (2, 2, 3))
        np.testing.assert_array_equal(result["pixel_cols"], [0, 1, 3])
        np.testing.assert_array_equal(result["pixel_rows"], [0, 0, 3])
        self.assertEqual(result["values"][0, 1, 2], 127)
        self.assertTrue(result["values"].mask[0, 1, 0])
        # Left/top are included; right/bottom are excluded without an epsilon adjustment.
        reader.read_points(**self.query, points=[(500000, 1000000)], point_crs="EPSG:32617", bands=[1])
        for point in ((500012, 999999), (500001, 999988)):
            with self.assertRaises(IndexError):
                reader.read_points(**self.query, points=[point], point_crs="EPSG:32617", bands=[1])

    def test_missing_zero_chunk_and_changed_chunk_cannot_turn_into_fill(self):
        reader = CubeReader(self.root)
        chunk = self.root / self.rows[0]["store_path"] / "image/c/0/0/0/0"
        self.assertTrue(chunk.is_file())
        original = chunk.read_bytes()
        chunk.write_bytes(original + b"corrupt")
        with self.assertRaisesRegex(ValueError, "Missing/corrupt cube chunk"):
            reader.read_window(**self.query, window=(0, 0, 1, 1), bands=[1])
        chunk.unlink()
        with self.assertRaisesRegex(ValueError, "Missing/corrupt cube chunk"):
            reader.read_points(**self.query, points=[(500001.5, 999998.5)],
                               point_crs="EPSG:32617", bands=[1])

    def test_index_tampering_is_detected_without_trusting_a_stale_cache(self):
        reader = CubeReader(self.root)
        table = self.root / "index/snapshots/first/slices.parquet"
        table.write_bytes(table.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "index changed"):
            reader.query(**self.query)
        with self.assertRaisesRegex(ValueError, "Parquet SHA256"):
            CubeReader(self.root)
        self.publish(self.rows, "next")
        manifest = self.root / "index/snapshots/next/manifest.json"
        manifest.write_bytes(manifest.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "manifest SHA256"):
            CubeReader(self.root)

    def test_memory_limit_empty_shapes_and_invalid_inputs(self):
        reader = CubeReader(self.root)
        with patch.object(scene_cube, "_verify_chunks", wraps=scene_cube._verify_chunks) as verifier:
            with self.assertRaises(MemoryError):
                reader.read_window(**self.query, window=(0, 0, 4, 4), bands=[1, 8], max_bytes=10)
        self.assertEqual(verifier.call_count, 0)
        empty_query = {**self.query, "start": "2026-01-01T00:00:00Z", "end": "2026-02-01T00:00:00Z"}
        empty = reader.read_window(**empty_query, window=(0, 0, 2, 2), bands=[1, 8])
        self.assertEqual(empty["values"].shape, (0, 2, 2, 2))
        self.assertIsNone(empty["dtype"])
        self.assertIsNone(empty["grid"])
        self.assertEqual(reader.read_window(**empty_query, window=(0, 0, 2, 2))["values"].shape, (0, 0, 2, 2))
        empty_points = reader.read_points(**empty_query, points=[(0, 0)], bands=[1, 8])
        self.assertEqual(empty_points["values"].shape, (0, 2, 1))
        no_points = reader.read_points(**self.query, points=[], bands=[1, 8])
        self.assertEqual(no_points["values"].shape, (2, 2, 0))
        with self.assertRaises(IndexError):
            reader.read_window(**self.query, window=(3, 3, 2, 2), bands=[1])
        with self.assertRaises(ValueError):
            reader.read_window(**self.query, window=(0, 0, 1, 1), bands=[1, 1])
        with self.assertRaisesRegex(MemoryError, "max_records"):
            reader.query(**self.query, max_records=1)
        with patch.object(scene_cube, "_open_segment", wraps=scene_cube._open_segment) as opener:
            with self.assertRaises(MemoryError):
                reader.read_window(**self.query, window=(0, 0, 4, 4), max_bytes=1)
        self.assertEqual(opener.call_count, 1)  # Budget failure opens only the initial layout.
        with self.assertRaisesRegex(MemoryError, "grouping"):
            reader.read_points(**self.query, points=[(0, 0)] * 1000, max_bytes=100)

    def test_neighborhood_matches_large_window_and_retains_core_address(self):
        query, central, references, _ = self.neighborhood_fixture(contract_version=2)
        reader = CubeReader(self.root)
        result = reader.read_neighborhood(**query, window=(0, 0, 4, 4), halo_pixels=1,
                                          bands=[1, 8], quality_policy="observed")
        self.assertEqual(result["values"].shape, (2, 2, 6, 6))
        self.assertEqual(result["core_window"], (1, 1, 4, 4))
        self.assertEqual(result["central_grid"], central)
        self.assertEqual(result["grid"]["transform"], [3, 0, 499985, 0, -3, 1000003])
        self.assertEqual(len(result["neighbor_status"]), 18)
        self.assertTrue(all(row["status"] == "available" for row in result["neighbor_status"]))
        for index, observation in enumerate(result["observation_ids"]):
            values, valid, known, clear = references[observation]
            np.testing.assert_array_equal(result["values"].data[index], values[0, [0, 7], 3:9, 3:9])
            np.testing.assert_array_equal(result["band_valid"][index], valid[0, [0, 7], 3:9, 3:9])
            np.testing.assert_array_equal(result["quality_known"][index], known[0, 3:9, 3:9])
            np.testing.assert_array_equal(result["clear"][index], clear[0, 3:9, 3:9])
        core = reader.read_window(**query, window=(0, 0, 4, 4), bands=[1, 8], quality_policy="observed")
        np.testing.assert_array_equal(result["values"][:, :, 1:5, 1:5], core["values"])
        self.assertFalse(result["values"].mask[0, 0, 0, 2])  # Unknown-quality context remains observed.
        strict = reader.read_neighborhood(**query, window=(0, 0, 4, 4), halo_pixels=1, bands=[1, 8])
        self.assertTrue(strict["values"].mask[0, 0, 0, 2])
        no_halo = reader.read_neighborhood(**query, window=(1, 1, 2, 2), halo_pixels=0, bands=[1])
        self.assertEqual(len(no_halo["neighbor_status"]), 2)
        self.assertEqual(no_halo["grid"]["transform"], [3, 0, 499991, 0, -3, 999997])

    def test_neighborhood_missing_same_day_tile_is_not_substituted(self):
        query, _, _, rows = self.neighborhood_fixture(missing={("source-A", "0_-1")})
        result = CubeReader(self.root).read_neighborhood(**query, window=(0, 0, 4, 4), halo_pixels=1,
                                                        bands=[1], quality_policy="observed")
        a, b = (result["observation_ids"].index(name) for name in ("source-A", "source-B"))
        self.assertTrue(result["values"].mask[a, :, 1:5, -1].all())
        self.assertFalse(result["band_valid"][a, :, 1:5, -1].any())
        self.assertFalse(result["quality_known"][a, 1:5, -1].any())
        self.assertFalse(result["values"].mask[b, :, 1:5, -1].any())
        missing = [row for row in result["neighbor_status"] if row["status"] == "missing"]
        self.assertEqual([(row["source_observation_id"], row["tile_id"]) for row in missing], [("source-A", "0_-1")])
        self.assertEqual(missing[0]["window"], (5, 1, 1, 4))
        # The same observation in another projection family cannot silently fill it either.
        other = {**next(row for row in rows if row["source_observation_id"] == "source-B" and row["tile_id"] == "0_-1"),
                 "source_observation_id": "source-A", "grid_family_id": "different-zone"}
        self.publish([*rows, other], "other-zone")
        still_missing = CubeReader(self.root).read_neighborhood(**query, window=(0, 0, 4, 4), halo_pixels=1,
                                                               bands=[1], quality_policy="observed")
        self.assertTrue(still_missing["values"].mask[a, :, 1:5, -1].all())

    def test_neighborhood_budget_identity_and_chunk_guards(self):
        with self.assertRaisesRegex(ValueError, "proven UTM"):
            CubeReader(self.root).read_neighborhood(**self.query, window=(0, 0, 1, 1), halo_pixels=0)
        query, _, _, rows = self.neighborhood_fixture()
        reader = CubeReader(self.root)
        with patch.object(scene_cube, "_verify_chunks", wraps=scene_cube._verify_chunks) as verifier:
            with self.assertRaises(MemoryError):
                reader.read_neighborhood(**query, window=(0, 0, 4, 4), halo_pixels=100, max_bytes=1000)
            self.assertEqual(verifier.call_count, 0)
        with self.assertRaises(ValueError):
            reader.read_neighborhood(**query, window=(0, 0, 1, 1), halo_pixels=-1)
        with self.assertRaises(IndexError):
            reader.read_neighborhood(**query, window=(3, 0, 2, 1), halo_pixels=1)
        neighbor = next(row for row in rows if row["source_observation_id"] == "source-A" and row["tile_id"] == "0_-1")
        chunk = self.root / neighbor["store_path"] / "image/c/0/0/0/0"
        chunk.unlink()
        with self.assertRaisesRegex(ValueError, "Missing/corrupt cube chunk"):
            reader.read_neighborhood(**query, window=(0, 0, 4, 4), halo_pixels=1, bands=[1])


if __name__ == "__main__":
    unittest.main()
