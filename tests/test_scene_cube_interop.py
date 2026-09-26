"""Optional independent Xarray consumer check; no Xarray runtime dependency."""

from importlib.util import find_spec
from pathlib import Path
import tempfile
import unittest

import numpy as np

from test_scene_cube import make_archive
from psgrits.scene_cube import ingest_plan, records
from psgrits.scene_cube_plan import build_cube_plan


@unittest.skipUnless(find_spec("xarray"), "Optional Xarray interoperability dependency is not installed")
class SceneCubeInteropTest(unittest.TestCase):
    def test_native_v3_dimensions_raw_dn_valid_zero_qa_coords_and_utc(self):
        import xarray as xr

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fixture = make_archive(root / "input")
            output = root / "cube"
            plan, _ = build_cube_plan(source_root=fixture["archive"].root, root=output,
                                      source_plan_id=fixture["source_plan"]["plan_id"],
                                      grid_spec=fixture["grid_spec"], chunk_size=3, min_free_gib=0)
            ingest_plan(plan, source_root=fixture["archive"].root, root=output)
            for record in records(output):
                path = output / record["store_path"]
                image = fixture["image_data"][record["scene_key"]]
                for decoded in (False, True):
                    with self.subTest(scene=record["scene_key"], decoded=decoded):
                        with xr.open_zarr(path, chunks=None, consolidated=False, decode_cf=decoded) as ds:
                            self.assertEqual(ds.image.dims, ("observation", "band", "y", "x"))
                            self.assertEqual(ds.image.dtype, np.dtype("uint16"))
                            np.testing.assert_array_equal(ds.image.values[0], image)
                            np.testing.assert_array_equal(ds.band_valid.values[0], image != 65535)
                            np.testing.assert_array_equal(ds.udm.values[0], fixture["udm_data"][record["scene_key"]])
                            self.assertEqual(ds.image.values[0, 0, 0, 0], 0)
                            self.assertTrue(ds.band_valid.values[0, 0, 0, 0])
                            self.assertFalse(ds.clear.values[0, 0, 0])
                            self.assertFalse(ds.quality_known.values[0, -1, -1])
                            np.testing.assert_array_equal(ds.x.values, 500001.5 + np.arange(6) * 3)
                            np.testing.assert_array_equal(ds.y.values, 999998.5 - np.arange(6) * 3)
                            self.assertIn("spatial_ref", ds)
                            self.assertEqual(ds.image.attrs["units"], "DN")
                            if decoded:
                                expected = np.datetime64(record["acquired_utc"].removesuffix("Z").removesuffix("+00:00"), "us")
                                self.assertEqual(ds.acquired_utc.values[0], expected)
                            else:
                                self.assertEqual(ds.acquired_utc.dtype, np.dtype("int64"))


if __name__ == "__main__":
    unittest.main()
