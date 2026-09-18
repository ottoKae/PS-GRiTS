"""Verify that Basemap quality thresholds use the research plot, not the full clip."""

import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import numpy as np
import rasterio
from rasterio.transform import from_origin

from tooling.audit_monthly_quality import audit_order


class QualityAuditTests(unittest.TestCase):
    def test_local_cloud_fraction_can_exceed_threshold_when_surroundings_are_clear(self):
        project = Path(__file__).resolve().parents[1]
        base = project.parents[1] / ".tmp" / "tests" / "psgrits" / uuid4().hex[:8]
        base.mkdir(parents=True, exist_ok=False)
        with tempfile.TemporaryDirectory(dir=base) as temp:
            root = Path(temp)
            folder = root / "downloads" / "order-1" / "mosaic"
            folder.mkdir(parents=True)
            profile = dict(driver="GTiff", width=10, height=10, crs="EPSG:4326",
                           transform=from_origin(0, 1, 0.1, 0.1), dtype="uint8")
            with rasterio.open(folder / "image.tif", "w", count=4, **profile) as dst:
                for band in (1, 2, 3):
                    dst.write(np.zeros((10, 10), dtype="uint8"), band)
                dst.write(np.full((10, 10), 255, dtype="uint8"), 4)
            with rasterio.open(folder / "udm.tif", "w", count=8, **profile) as dst:
                clear = np.ones((10, 10), dtype="uint8")
                clear[:2, :2] = 0
                cloud = np.zeros((10, 10), dtype="uint8")
                cloud[:2, :2] = 1
                for band in range(1, 9):
                    dst.write(clear if band == 1 else cloud if band == 6 else
                              np.zeros((10, 10), dtype="uint8"), band)
            manifest = {"files": [
                {"path": "mosaic/image.tif", "annotations": {"planet/quad_id": "q1", "planet/asset_type": "quad"}},
                {"path": "mosaic/udm.tif", "annotations": {"planet/quad_id": "q1", "planet/asset_type": "ortho_udm2"}},
            ]}
            (root / "downloads" / "order-1" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            polygon = {"type": "Polygon", "coordinates": [[[0, 1], [0.2, 1], [0.2, 0.8], [0, 0.8], [0, 1]]]}
            row = audit_order(root, {"order_id": "order-1"},
                              {"products": [{"mosaic_name": "monthly_mosaic"}]}, polygon, 0.9)
            self.assertEqual(row["valid_pixels"], 4)
            self.assertEqual(row["cloud_fraction"], 1.0)
            self.assertEqual(row["cloud_over_threshold"], "true")
            self.assertEqual(row["nonclear_over_threshold"], "true")


if __name__ == "__main__":
    unittest.main()
