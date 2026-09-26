import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.warp import reproject, transform

from psgrits.scene_archive import SceneArchive
from psgrits.scene_quality import audit_observation, decode_udm2
from psgrits.scene_reader import (_utc, iter_scene_grid_windows, read_scene_timeseries,
                                  resolve_scene_assets, validate_target_grid)


class SceneReaderQualityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.affine = Affine(3, 0, 500000, 0, -3, 1000)

    def tearDown(self):
        self.temp.cleanup()

    def raster(self, name, data, *, affine=None, nodata=None, mask=None):
        path = self.root / name
        with rasterio.open(path, "w", driver="GTiff", width=data.shape[2], height=data.shape[1],
                           count=data.shape[0], dtype=data.dtype, crs="EPSG:32617",
                           transform=affine or self.affine, nodata=nodata) as target:
            target.write(data)
            if mask is not None:
                target.write_mask(mask)
        return path

    def grid(self, width=6, height=4, affine=None):
        return {"crs": "EPSG:32617", "transform": list(affine or self.affine)[:6],
                "width": width, "height": height}

    def test_nearest_matches_independent_warp_and_chunks_preserve_masks(self):
        data = np.arange(48, dtype="uint16").reshape(2, 4, 6)
        data[1, 1, 2] = 9999
        path = self.raster("image.tif", data, nodata=9999)
        affine = self.affine * Affine.translation(-1, -1)
        grid = self.grid(8, 6, affine)
        actual = np.zeros((2, 6, 8), dtype=data.dtype)
        validity = np.zeros(actual.shape, dtype=bool)
        for chunk in iter_scene_grid_windows(path, grid, [1, 2], chunk_size=2):
            col, row, width, height = chunk["window"]
            actual[:, row:row + height, col:col + width] = chunk["values"]
            validity[:, row:row + height, col:col + width] = chunk["band_valid"]
            self.assertFalse(chunk["quality_known"].any())
            self.assertEqual(chunk["quality_state"], "missing")
        reference = np.zeros_like(actual)
        masks = np.zeros(actual.shape, dtype="uint8")
        for index in range(2):
            parameters = dict(src_transform=self.affine, src_crs="EPSG:32617",
                              dst_transform=affine, dst_crs="EPSG:32617", resampling=Resampling.nearest)
            reproject(data[index], reference[index], **parameters)
            reproject((data[index] != 9999).astype("uint8"), masks[index], **parameters)
        np.testing.assert_array_equal(actual, reference)
        np.testing.assert_array_equal(validity, masks > 0)
        self.assertTrue(validity[0, 1, 1])  # a real DN=0 is not missing
        self.assertFalse(validity[1, 2, 3])

    def test_per_band_nan_and_explicit_mask(self):
        data = np.ones((2, 4, 6), dtype="float32")
        data[0, 0, 0] = np.nan
        mask = np.full((4, 6), 255, dtype="uint8")
        mask[1, 1] = 0
        path = self.raster("float.tif", data, nodata=float("nan"), mask=mask)
        chunk = next(iter_scene_grid_windows(path, self.grid(), [1, 2]))
        self.assertFalse(chunk["band_valid"][0, 0, 0])
        self.assertTrue(chunk["band_valid"][1, 0, 0])
        self.assertFalse(chunk["band_valid"][:, 1, 1].any())

    def test_reprojection_to_basemap_crs_is_independent_of_chunk_edges(self):
        data = np.arange(2 * 32 * 32, dtype="uint16").reshape(2, 32, 32)
        path = self.raster("image.tif", data)
        xs, ys = transform("EPSG:32617", "EPSG:3857", [500001.5], [998.5])
        affine = Affine(4.77, 0, xs[0], 0, -4.77, ys[0])
        grid = {**self.grid(20, 20, affine), "crs": "EPSG:3857"}
        expected = np.zeros((2, 20, 20), dtype="uint16")
        for band in range(2):
            reproject(data[band], expected[band], src_transform=self.affine, src_crs="EPSG:32617",
                      dst_transform=affine, dst_crs="EPSG:3857", resampling=Resampling.nearest)
        for size in (3, 20):
            actual = np.zeros_like(expected)
            for chunk in iter_scene_grid_windows(path, grid, [1, 2], chunk_size=size):
                col, row, width, height = chunk["window"]
                actual[:, row:row + height, col:col + width] = chunk["values"]
            np.testing.assert_array_equal(actual, expected)

    def test_timeseries_keeps_two_same_day_observations_and_explicit_quality_mask(self):
        data = np.zeros((2, 4, 6), dtype="uint16")
        self.raster("image.tif", data)
        udm = np.zeros((8, 4, 6), dtype="uint8")
        udm[0], udm[6] = 1, 100
        udm[0, 0, 0], udm[5, 0, 0] = 0, 1
        self.raster("quality.tif", udm, nodata=0)
        assets = {role: {"asset_id": role, "relative_path": role + ".tif",
                         "asset_type": "ortho_udm2" if role == "quality" else "image"}
                  for role in ("image", "quality")}
        observations = [dict(observation_id=str(index), acquired_utc="2025-01-01T00:00:00Z",
                             snapshot="frozen", assets=assets) for index in range(2)]
        arguments = dict(root=self.root, plot_id="plot", start="2025-01-01T00:00:00Z",
                         end="2025-01-02T00:00:00Z", bands=[1, 2], target_grid=self.grid(),
                         plan_id="plan", input_id="input", geometry_version="geometry")
        with patch("psgrits.scene_reader.resolve_scene_assets", return_value=observations):
            values, provenance = read_scene_timeseries(**arguments)
            self.assertEqual(values.shape, (2, 2, 4, 6))
            self.assertTrue(values.mask[:, :, 0, 0].all())
            self.assertFalse(values.mask[:, :, 1:, :].any())
            self.assertEqual(values[0, 0, 1, 0], 0)
            self.assertEqual(len(provenance), 2)
            self.assertEqual(provenance[0]["quality_state"], "family_common")
            with self.assertRaises(MemoryError):
                read_scene_timeseries(**arguments, max_bytes=1)
            values, _ = read_scene_timeseries(**arguments, quality_policy="valid-only")
            self.assertFalse(values.mask.any())
            del assets["quality"]
            values, _ = read_scene_timeseries(**arguments)
            self.assertTrue(values.mask.all())

    def test_udm_zero_categories_confidence_and_unknown_versions(self):
        image = self.raster("image.tif", np.zeros((2, 4, 6), dtype="uint16"))
        udm = np.zeros((8, 4, 6), dtype="uint8")
        udm[0] = 1
        udm[6] = 0  # confidence zero is legal, not an absent quality observation
        udm[0, 0, 0], udm[6, 0, 0] = 0, 80  # confidence alone cannot classify a pixel
        udm[7, 0, 1] = 1  # blackfill
        udm[7, 0, 2] = 4  # unusable blue bit: quality known, clear analysis rejected
        udm[5, 0, 3] = 1  # contradictory two classes
        quality = self.raster("quality.tif", udm, nodata=0)
        result = next(iter_scene_grid_windows(image, self.grid(), [1, 2], quality_path=quality,
                                               udm_version="UDM2.1"))
        np.testing.assert_array_equal(result["udm"], udm)
        self.assertEqual(result["quality_state"], "version_known")
        self.assertEqual(result["quality_known"].sum(), 21)
        self.assertEqual(result["clear"].sum(), 20)
        for version in (None, "UDM3"):
            decoded = decode_udm2(udm, np.ones((4, 6), dtype=bool), version)
            self.assertFalse(decoded["quality_known"].any())
            self.assertFalse(decoded["clear"].any())
        family = decode_udm2(udm, np.ones((4, 6), dtype=bool), "UDM2")
        self.assertEqual(family["quality_state"], "family_common")

    def test_quality_grid_is_explicitly_aligned_for_derived_reads(self):
        image = self.raster("image.tif", np.ones((1, 4, 6), dtype="uint16"))
        udm = np.zeros((8, 4, 6), dtype="uint8")
        udm[0], udm[6] = 1, 100
        quality = self.raster("quality.tif", udm, affine=self.affine * Affine.translation(1, 0))
        result = next(iter_scene_grid_windows(image, self.grid(), [1], quality_path=quality,
                                               udm_version="UDM2"))
        self.assertFalse(result["quality_known"][:, 0].any())
        self.assertTrue(result["quality_known"][:, 1:].all())

    def test_audit_denominator_includes_off_scene_and_rejects_shifted_quality(self):
        archive = SceneArchive(self.root)
        data = np.zeros((2, 4, 6), dtype="uint16")
        data[1, 0, 0] = 9999
        self.raster("image.tif", data, nodata=9999)
        udm = np.zeros((8, 4, 6), dtype="uint8")
        udm[0], udm[6] = 1, 100
        self.raster("quality.tif", udm, nodata=0)
        assets = {role: {"asset_id": role, "relative_path": role + ".tif",
                         "integrity_status": "verified", "asset_type": "ortho_udm2" if role == "quality" else "image"}
                  for role in ("image", "quality")}
        corners = [self.affine * point for point in ((0, 0), (12, 0), (12, 4), (0, 4), (0, 0))]
        parameters = dict(archive=archive, input_id="input", plot_id="plot", geometry_version="geometry",
                          observation={"assets": assets}, geometry={"type": "Polygon", "coordinates": [corners]},
                          geometry_crs="EPSG:32617")
        audit = audit_observation(**parameters)
        self.assertEqual((audit["requested_pixels"], audit["observed_pixels"], audit["classified_pixels"]),
                         (48, 23, 23))
        self.assertEqual(audit["valid_coverage_fraction"], 23 / 48)
        self.raster("quality.tif", udm, affine=self.affine * Affine.translation(0.5, 0))
        with self.assertRaisesRegex(ValueError, "grids differ"):
            audit_observation(**parameters)

    def test_grid_limits_and_utc_sorting(self):
        for change in ({"width": 2.5}, {"height": True}, {"height": 0},
                       {"transform": [0, 0, 0, 0, -3, 0]}, {"transform": [3, 0, float("nan"), 0, -3, 0]}):
            with self.assertRaises(ValueError):
                validate_target_grid({**self.grid(), **change})
        with self.assertRaisesRegex(ValueError, "UTC offset"):
            _utc("2025-01-01T00:00:00")
        membership = dict(plan_id="plan", input_id="input", plot_id="plot", geometry_version="geometry",
                          profile="sr8", selected=True, observation_processing_id="processing")
        observations = [dict(observation_id=scene, scene_key=scene, observation_processing_id="processing",
                             profile="sr8", is_active=True, acquired_utc=timestamp,
                             image_asset_id="image", metadata_asset_id="metadata")
                        for scene, timestamp in (("earlier", "2025-01-01T01:00:00+02:00"),
                                                 ("later", "2025-01-01T00:30:00Z"))]
        rows = {"observations": observations,
                "memberships": [{**membership, "scene_key": scene} for scene in ("earlier", "later")],
                "assets": [{"asset_id": role} for role in ("image", "metadata")]}
        with patch("psgrits.scene_reader.current_snapshot", return_value=self.root), \
             patch("psgrits.scene_reader._read_rows", side_effect=lambda path, table: rows[table]):
            resolved = resolve_scene_assets(self.root, "plot", "2024-12-31T00:00:00Z", "2025-01-02T00:00:00Z",
                                            plan_id="plan", input_id="input", geometry_version="geometry")
        self.assertEqual([row["observation_id"] for row in resolved], ["earlier", "later"])
        self.assertEqual(resolved[0]["acquired_utc"], "2024-12-31T23:00:00Z")
        image = self.raster("image.tif", np.ones((1, 4, 6), dtype="uint16"))
        with self.assertRaises(MemoryError):
            list(iter_scene_grid_windows(image, self.grid(), [1], max_source_bytes=1))


if __name__ == "__main__":
    unittest.main()
