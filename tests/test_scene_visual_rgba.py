"""An explicit uint8 RGBA Visual delivery retains its real alpha band."""
import hashlib
import tempfile
import unittest
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import ColorInterp
from rasterio.transform import from_origin

from psgrits.scene_archive import SceneArchive


class SceneVisualRgbaTest(unittest.TestCase):
    def test_visual_band_contract(self):
        for count, alpha, accepted in ((3, False, True), (4, True, True), (4, False, False)):
            with self.subTest(count=count, alpha=alpha):
                with tempfile.TemporaryDirectory() as temp:
                    archive = SceneArchive(Path(temp) / "archive")
                    path = archive.root / "delivery.tif"
                    with rasterio.open(
                        path,
                        "w",
                        driver="GTiff",
                        width=9,
                        height=8,
                        count=count,
                        dtype="uint8",
                        crs="EPSG:32751",
                        transform=from_origin(400000, 9700000, 3, 3),
                    ) as dst:
                        dst.write(np.full((count, 8, 9), 128, dtype="uint8"))
                        dst.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue) + (
                            (ColorInterp.alpha if alpha else ColorInterp.gray,) if count == 4 else ()
                        )
                    record = {
                        "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "relative_path": path.name,
                        "size_bytes": path.stat().st_size,
                    }
                    with archive.connect() as db:
                        db.execute(
                            "INSERT INTO objects VALUES (?,?,?,?,?)",
                            (record["source_sha256"], path.name, record["size_bytes"], "image/tiff", "2026-10-16"),
                        )
                    args = dict(
                        scene_id="rgba-test",
                        role="image",
                        asset_type="ortho_visual",
                        processing={"extent_mode": "full_scene"},
                        object_record=record,
                        original_filename=path.name,
                        media_type="image/tiff",
                        profile="visual",
                    )
                    if not accepted:
                        with self.assertRaisesRegex(ValueError, "requires 3 bands"):
                            archive.register_asset(**args)
                        continue
                    header = archive.register_asset(**args)
                    self.assertEqual(header["band_count"], count)
                    with archive.connect() as db:
                        rows = db.execute(
                            "SELECT * FROM bands WHERE asset_id=? ORDER BY band_index",
                            (header["asset_id"],),
                        ).fetchall()
                    expected = ["red", "green", "blue"] + (["alpha"] if alpha else [])
                    self.assertEqual([row[2] for row in rows], expected)
