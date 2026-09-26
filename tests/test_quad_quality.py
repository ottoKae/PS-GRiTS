"""Legacy Quad quality semantics and complete pixel-hash verification."""
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from psgrits.cube import active_components, ingest_raster, verify_active_components
from psgrits.quad_quality import _measure_quad


class QuadQualityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.geometry = {"type": "Polygon", "coordinates": [[[0, 0], [4, 0], [4, 4], [0, 4], [0, 0]]]}

    def ingest(self, component, values, nodata=None, mask=None, month="2025-01", chunk_size=3):
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", width=4, height=4, count=values.shape[0], dtype="uint8",
                             crs="EPSG:4326", transform=from_origin(0, 4, 1, 1), nodata=nodata) as target:
                target.write(values)
                if mask is not None:
                    target.write_mask(mask)
            payload = memory.read()
        ingest_raster(io.BytesIO(payload), root=self.root,
                      product={"series_id": "series", "mosaic_id": f"mosaic-{month}", "quad_id": "quad", "month": month},
                      component=component, chunk_size=chunk_size,
                      manifest_entry={"path": f"{component}.tif", "size": len(payload),
                                      "digests": {"sha256": hashlib.sha256(payload).hexdigest()}})
        return next(row for row in active_components(self.root) if row["component"] == component and row["month"] == month)

    def test_yearly_store_accepts_complete_hash_windows_with_changed_ingest_size(self):
        values = np.ones((4, 4, 4), dtype="uint8")
        first = self.ingest("image", values, month="2025-01", chunk_size=2)
        second = self.ingest("image", values + 1, month="2025-02", chunk_size=3)
        self.assertEqual(first["store_path"], second["store_path"])
        results = verify_active_components(self.root)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(row["status"] == "verified" and row["windows_checked"] == 32 for row in results))

    def test_udm_categorical_zeros_remain_known_but_explicit_masks_and_invalid_classes_do_not(self):
        image = self.ingest("image", np.full((4, 4, 4), 255, dtype="uint8"))
        udm = np.zeros((8, 4, 4), dtype="uint8")
        udm[0, :, :2], udm[5, :, 2:], udm[6] = 1, 1, 100
        quality = self.ingest("udm2", udm, nodata=0)
        result = _measure_quad(self.root, image, quality, self.geometry)
        self.assertEqual({key: result[key] for key in ("valid", "known", "clear", "cloud")},
                         {"valid": 16, "known": 16, "clear": 8, "cloud": 8})
        mask = np.full((4, 4), 255, dtype="uint8")
        mask[0, 0] = 0
        udm[0, 0, 2] = 1  # two classes at once: unknown, not clear or cloud
        udm[7, 1, 2] = 1  # blackfill: unknown
        quality = self.ingest("udm2", udm, nodata=0, mask=mask)
        result = _measure_quad(self.root, image, quality, self.geometry)
        self.assertEqual({key: result[key] for key in ("valid", "known", "clear", "cloud")},
                         {"valid": 16, "known": 13, "clear": 7, "cloud": 6})

    def test_verifier_requires_all_arrays_and_unique_complete_window_coverage(self):
        image = self.ingest("image", np.ones((4, 4, 4), dtype="uint8"))
        path = self.root / image["metadata_path"]
        original = json.loads(path.read_text("utf-8"))
        baseline = verify_active_components(self.root)[0]
        self.assertEqual((baseline["status"], baseline["windows_checked"]), ("verified", 32))
        for mutation in ("empty", "missing_array", "missing_window", "duplicate_window", "wrong_bounds"):
            with self.subTest(mutation=mutation):
                changed = json.loads(json.dumps(original))
                hashes = changed["window_hashes"]
                if mutation == "empty":
                    hashes.clear()
                elif mutation == "missing_array":
                    hashes.pop("mask_4")
                elif mutation == "missing_window":
                    hashes["band_1"].pop()
                elif mutation == "duplicate_window":
                    hashes["band_1"][-1] = dict(hashes["band_1"][0])
                else:
                    hashes["band_1"][-1]["width"] += 1
                path.write_text(json.dumps(changed), encoding="utf-8")
                self.assertEqual(verify_active_components(self.root)[0]["status"], "corrupt")
        path.write_text(json.dumps(original), encoding="utf-8")
        self.assertEqual(verify_active_components(self.root)[0]["status"], "verified")


if __name__ == "__main__":
    unittest.main()
