import hashlib
import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import rasterio
import zarr
from rasterio.transform import from_origin

from psgrits.basemap_archive import (ingest_basemap, publish_index, read_timeseries,
                                     records, verify_archive, verify_record)
from psgrits.cube import _digest
from psgrits.cli import main


class BasemapArchiveTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.root = self.directory / "archive"

    def source(self, name="quad.tif", *, count=3, dtype="uint8", offset=0, resolution=3, width=6, height=4):
        path = self.directory / name
        data = (np.arange(count * height * width).reshape(count, height, width) + offset).astype(dtype)
        nodata = np.nan if dtype.startswith("float") else 0
        if dtype.startswith("float"):
            data[0, 0, 0] = np.nan
        mask = np.full((height, width), 255, dtype="uint8")
        mask[1, 2] = 0
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True):
            with rasterio.open(path, "w", driver="GTiff", width=width, height=height, count=count,
                               dtype=dtype, crs="EPSG:32650", nodata=nodata,
                               transform=from_origin(500000, 4000000, resolution, resolution)) as dst:
                dst.write(data)
                dst.write_mask(mask)
                dst.scales = tuple(0.01 for _ in range(count))
                dst.offsets = tuple(1.5 for _ in range(count))
                for index in range(1, count + 1):
                    dst.set_band_description(index, f"source_band_{index}")
                    dst.set_band_unit(index, "reflectance")
        return path, data, mask

    def product(self, **changes):
        return {"product_id": "opaque product/id", "series_id": None, "mosaic_id": "mosaic-one",
                "mosaic_name": "quarterly_custom", "quad_id": "123-456",
                "cadence_raw": "provider-custom", "cadence": "unknown",
                "source_first_acquired": "2025-01-01T00:00:00Z",
                "source_last_acquired": "2025-03-31T23:59:59Z",
                "provider_field": {"unrecognized": True}, **changes}

    def ingest(self, path, product=None):
        record = ingest_basemap(path, root=self.root, product=product or self.product(),
                                expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), chunk_size=3)
        publish_index(self.root)
        return record

    def test_lossless_native_layouts_masks_and_metadata(self):
        for count, dtype in ((3, "uint8"), (4, "uint16"), (5, "uint16"), (8, "uint16"), (9, "float32")):
            with self.subTest(count=count, dtype=dtype):
                path, data, mask = self.source(f"{count}.tif", count=count, dtype=dtype)
                product = self.product(product_id=f"native-{count}-{dtype}")
                product["mosaic_metadata"] = {"datatype": dtype}
                record = self.ingest(path, product)
                actual = read_timeseries(self.root, product_id=product["product_id"], quad_id=product["quad_id"])
                self.assertEqual(record["product"], product)
                self.assertEqual(record["catalog_validation"]["datatype"]["status"], "verified")
                self.assertEqual(record["header"]["bands"][0]["unit"], "reflectance")
                self.assertEqual(record["header"]["bands"][0]["scale"], 0.01)
                self.assertEqual(record["header"]["bands"][0]["offset"], 1.5)
                self.assertEqual(actual["observations"][0]["representation_id"], record["representation_id"])
                for index in range(count):
                    np.testing.assert_array_equal(actual["pixels"][f"band_{index + 1}"][0], data[index])
                    np.testing.assert_array_equal(actual["masks"][f"band_{index + 1}"][0], mask)
                self.assertEqual(self.ingest(path, product)["status"], "reused")
        self.assertEqual(len(records(self.root)), 5)
        self.assertTrue(all(row["status"] == "verified" for row in verify_archive(self.root)))

    def test_products_mosaics_revisions_and_pinned_snapshots(self):
        path, original, _ = self.source()
        first = self.ingest(path)
        second = self.ingest(path, self.product(product_id="other-product", series_id="other-series"))
        self.assertNotEqual(first["store_path"], second["store_path"])
        snapshot = publish_index(self.root)
        self.assertEqual(publish_index(self.root), snapshot)
        third = self.ingest(path, self.product(mosaic_id="mosaic-two"))
        fourth = self.ingest(path, self.product(provider_field={"revised_metadata": True}))
        path, revised, _ = self.source(offset=10)
        fifth = self.ingest(path)
        self.assertEqual(len({row["store_path"] for row in (first, second, third, fourth, fifth)}), 5)
        self.assertNotEqual(publish_index(self.root), snapshot)
        pinned = read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"], snapshot=snapshot)
        self.assertEqual(len(pinned["observations"]), 1)
        np.testing.assert_array_equal(pinned["pixels"]["band_1"][0], original[0])
        with self.assertRaisesRegex(ValueError, "Multiple source revisions"):
            read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"])
        all_revisions = read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"],
                                         representation_ids=[row["representation_id"] for row in (first, third, fourth, fifth)])
        self.assertEqual(len(all_revisions["observations"]), 4)
        explicit_products = read_timeseries(self.root, product_id=[first["product_id"], second["product_id"]],
                                             quad_id=first["quad_id"], snapshot=snapshot)
        self.assertEqual(len(explicit_products["observations"]), 2)

    def test_weekly_and_biweekly_products_keep_independent_native_segments(self):
        path, data, _ = self.source()
        archived = [self.ingest(path, self.product(product_id=f"product-{cadence}",
                                                   cadence_kind=cadence, cadence_raw=interval))
                    for cadence, interval in (("weekly", "p1w"), ("biweekly", "p2w"))]
        self.assertEqual(len({row["store_path"] for row in archived}), 2)
        self.assertEqual(len({row["source_sha256"] for row in archived}), 1)
        for row in archived:
            actual = read_timeseries(self.root, product_id=row["product_id"], quad_id=row["quad_id"])
            self.assertEqual(len(actual["observations"]), 1)
            self.assertEqual(actual["observations"][0]["product"]["cadence_kind"], row["product"]["cadence_kind"])
            np.testing.assert_array_equal(actual["pixels"]["band_1"][0], data[0])

    def test_incompatible_grids_and_bands_require_explicit_selection(self):
        path, _, _ = self.source()
        first = self.ingest(path)
        path, _, _ = self.source("new-grid.tif", resolution=6)
        second = self.ingest(path, self.product(product_id="second-grid"))
        with self.assertRaisesRegex(ValueError, "Incompatible"):
            read_timeseries(self.root, product_id=[first["product_id"], second["product_id"]], quad_id=first["quad_id"])
        self.ingest(path)
        with self.assertRaisesRegex(ValueError, "Incompatible"):
            read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"])
        selected = read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"], grid_id=first["grid_id"])
        self.assertEqual(len(selected["observations"]), 1)
        path, _, _ = self.source("four-bands.tif", count=4)
        self.ingest(path)
        with self.assertRaisesRegex(ValueError, "Incompatible"):
            read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"], grid_id=first["grid_id"])
        selected = read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"],
                                   grid_id=first["grid_id"], band_schema_id=first["band_schema_id"], bands=[2])
        self.assertEqual(list(selected["pixels"]), ["band_2"])

    def test_recovery_and_corruption_are_not_silently_reused(self):
        path, _, _ = self.source()
        record = self.ingest(path)
        with closing(sqlite3.connect(self.root / "basemap.sqlite")) as db:
            db.execute("DELETE FROM observations")
            db.commit()
        self.assertTrue(any(row["status"] == "corrupt" for row in verify_archive(self.root)))
        recovered = self.ingest(path)
        self.assertEqual(recovered["status"], "recovered")
        verify_record(self.root, recovered)
        group = zarr.open_group(str(self.root / record["store_path"]), mode="a")
        group["image"]["mask_1"][0, 0, 0] = 0
        self.assertEqual(verify_archive(self.root)[0]["status"], "corrupt")
        with self.assertRaisesRegex(ValueError, "Pixel checksum"):
            self.ingest(path)
        with self.assertRaisesRegex(ValueError, "Pixel checksum"):
            read_timeseries(self.root, product_id=record["product_id"], quad_id=record["quad_id"])

    def test_metadata_hash_and_legacy_root_guards(self):
        path, _, _ = self.source()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            ingest_basemap(path, root=self.root, product=self.product(), expected_sha256="0" * 64)
        self.assertFalse(self.root.exists())
        self.root.mkdir()
        (self.root / "operations.sqlite").touch()
        with self.assertRaisesRegex(ValueError, "separate root"):
            self.ingest(path)
        (self.root / "operations.sqlite").unlink()
        record = self.ingest(path)
        metadata_path = self.root / record["store_path"] / "provenance.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["product"]["cadence"] = "monthly"
        metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "checksum"):
            verify_record(self.root, record)

    def test_default_reads_only_the_published_generation(self):
        path, _, _ = self.source()
        first = ingest_basemap(path, root=self.root, product=self.product(),
                               expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), chunk_size=3)
        with self.assertRaisesRegex(FileNotFoundError, "publish_index"):
            read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"])
        snapshot = publish_index(self.root)
        ingest_basemap(path, root=self.root, product=self.product(mosaic_id="new-mosaic"),
                        expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), chunk_size=3)
        self.assertEqual(len(records(self.root)), 2)
        self.assertEqual(len(read_timeseries(self.root, product_id=first["product_id"],
                                              quad_id=first["quad_id"])["observations"]), 1)
        snapshot.write_bytes(snapshot.read_bytes() + b"corrupt")
        with self.assertRaisesRegex(ValueError, "checksum"):
            read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"])

    def test_missing_ledger_fails_verification_and_cannot_be_recreated_as_empty(self):
        self.assertEqual(records(self.root), [])
        self.assertEqual(verify_archive(self.root), [])
        path, _, _ = self.source()
        self.ingest(path)
        (self.root / "basemap.sqlite").unlink()
        for operation in (lambda: records(self.root), lambda: publish_index(self.root), lambda: self.ingest(path)):
            with self.assertRaisesRegex(ValueError, "ledger is missing"):
                operation()
        report = self.directory / "verification.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["basemap-verify", "--output", str(self.root), "--report", str(report)]), 1)
        self.assertEqual(json.loads(report.read_text())["corrupt"], 1)
        self.assertFalse((self.root / "basemap.sqlite").exists())

    def test_current_pointer_integrity_and_missing_ledger_members_fail_verification(self):
        path, _, _ = self.source()
        first = self.ingest(path)
        pointer_path = self.root / "index/current.json"
        pointer = json.loads(pointer_path.read_text())
        for change in ({"sha256": "0" * 64}, {"path": "index/wrong/observations.parquet"},
                       {"generation": pointer["generation"][:24] + "0" * 40}):
            with self.subTest(change=change):
                pointer_path.write_text(json.dumps({**pointer, **change}))
                self.assertTrue(any(row["status"] == "corrupt" for row in verify_archive(self.root)))
        pointer_path.unlink()
        self.assertTrue(any(row["status"] == "corrupt" for row in verify_archive(self.root)))
        pointer_path.write_text(json.dumps(pointer))
        with closing(sqlite3.connect(self.root / "basemap.sqlite")) as db:
            db.execute("DELETE FROM observations WHERE commit_key=?", (first["commit_key"],))
            db.commit()
        report = self.directory / "missing-row.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["basemap-verify", "--output", str(self.root), "--report", str(report)]), 1)
        self.assertGreater(json.loads(report.read_text())["corrupt"], 0)
        # Publishing the remaining empty ledger must not hide the surviving evidence.
        publish_index(self.root)
        self.assertTrue(any(row["status"] == "corrupt" for row in verify_archive(self.root)))

    def test_historical_snapshot_checks_every_projection_and_schema(self):
        path, _, _ = self.source()
        record = self.ingest(path)
        snapshot = publish_index(self.root)
        self.ingest(path, self.product(mosaic_id="later"))
        original = snapshot.read_bytes()
        table = pq.read_table(snapshot)
        for name in table.column_names:
            if name == "record_json":
                continue
            with self.subTest(column=name):
                changed = table.set_column(table.schema.get_field_index(name), name, pa.array(["forged"]))
                pq.write_table(changed, snapshot)
                with self.assertRaisesRegex(ValueError, "columns/schema"):
                    read_timeseries(self.root, product_id=record["product_id"], quad_id=record["quad_id"], snapshot=snapshot)
                self.assertTrue(any(row["status"] == "corrupt" for row in verify_archive(self.root)))
                snapshot.write_bytes(original)
        changed = table.set_column(0, "commit_key", pa.array([record["commit_key"]], type=pa.large_string()))
        pq.write_table(changed, snapshot)
        with self.assertRaisesRegex(ValueError, "columns/schema"):
            read_timeseries(self.root, product_id=record["product_id"], quad_id=record["quad_id"], snapshot=snapshot)
        self.assertTrue(any(row["status"] == "corrupt" for row in verify_archive(self.root)))
        snapshot.write_bytes(original)
        self.assertTrue(all(row["status"] == "verified" for row in verify_archive(self.root)))

    def test_current_snapshot_projection_change_fails_verifier_checksum(self):
        path, _, _ = self.source()
        self.ingest(path)
        snapshot = publish_index(self.root)
        table = pq.read_table(snapshot)
        pq.write_table(table.set_column(table.schema.get_field_index("product_id"), "product_id", pa.array(["forged"])), snapshot)
        result = verify_archive(self.root)
        self.assertTrue(any(row["status"] == "corrupt" and "checksum" in str(row["errors"]) for row in result))

    def test_incomplete_manifest_and_external_masks_are_rejected(self):
        path, _, _ = self.source()
        record = self.ingest(path)
        metadata_path = self.root / record["store_path"] / "provenance.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["window_hashes"]["band_1"] = []
        metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
        record["metadata_sha256"] = _digest(metadata)
        with self.assertRaisesRegex(ValueError, "every source window"):
            verify_record(self.root, record)
        external = self.directory / "external.tif"
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=False):
            with rasterio.open(external, "w", driver="GTiff", width=6, height=4, count=1,
                               dtype="uint8", crs="EPSG:32650", transform=from_origin(0, 0, 3, 3)) as dst:
                dst.write(np.ones((1, 4, 6), dtype="uint8"))
                dst.write_mask(np.full((4, 6), 255, dtype="uint8"))
        self.assertTrue(external.with_suffix(".tif.msk").exists())
        with self.assertRaisesRegex(ValueError, "external.*dependencies"):
            self.ingest(external)

    def test_per_observation_statistics_do_not_change_band_semantics(self):
        path, _, _ = self.source()
        with rasterio.open(path, "r+") as dst:
            dst.update_tags(1, STATISTICS_MINIMUM="1", STATISTICS_MAXIMUM="10")
        first = self.ingest(path)
        with rasterio.open(path, "r+") as dst:
            dst.update_tags(1, STATISTICS_MINIMUM="2", STATISTICS_MAXIMUM="20")
        second = self.ingest(path, self.product(mosaic_id="mosaic-two"))
        self.assertNotEqual(first["header"]["bands"][0]["tags"], second["header"]["bands"][0]["tags"])
        self.assertEqual(first["band_schema_id"], second["band_schema_id"])
        actual = read_timeseries(self.root, product_id=first["product_id"], quad_id=first["quad_id"])
        self.assertEqual(len(actual["observations"]), 2)

    def test_time_order_uses_utc_and_preserves_unknown_source_values(self):
        path, _, _ = self.source()
        times = [("later", "2024-12-31T23:45:00Z"), ("earlier", "2025-01-01T00:30:00+01:00"),
                 ("unknown-a", "2024-01-01T00:00:00"), ("unknown-b", "invalid"),
                 ("unknown-c", {"unrecognized": True})]
        for mosaic_id, value in times:
            self.ingest(path, self.product(mosaic_id=mosaic_id, source_first_acquired=value))
        actual = read_timeseries(self.root, product_id=self.product()["product_id"], quad_id=self.product()["quad_id"])
        self.assertEqual([row["mosaic_id"] for row in actual["observations"]],
                         ["earlier", "later", "unknown-a", "unknown-b", "unknown-c"])
        self.assertEqual({row["mosaic_id"]: row["product"]["source_first_acquired"] for row in actual["observations"]},
                         dict(times))

    def test_clear_catalog_mismatches_fail_before_commit(self):
        path, _, _ = self.source(width=4, height=4)
        matching = {"datatype": "Byte", "coordinate_system": "EPSG:32650", "grid": {"quad_size": 4}, "bands": 99}
        for mismatch in ({"datatype": "uint16"}, {"coordinate_system": "EPSG:3857"}, {"grid": {"quad_size": 5}}):
            with self.subTest(mismatch=mismatch):
                with self.assertRaisesRegex(ValueError, "Catalog.*contradicts"):
                    self.ingest(path, self.product(mosaic_metadata={**matching, **mismatch}))
                self.assertFalse(self.root.exists())
        record = self.ingest(path, self.product(mosaic_metadata=matching))
        self.assertEqual([record["catalog_validation"][key]["status"]
                          for key in ("datatype", "coordinate_system", "quad_size")], ["verified"] * 3)
        self.assertEqual(record["catalog_validation"]["bands"]["status"], "not_inferred")
        self.assertEqual(record["delivery_scope"], "main_quad_image")
        self.assertEqual(record["ancillary_assets_status"], "not_requested")
        attrs = zarr.open_group(str(self.root / record["store_path"]), mode="r").attrs
        self.assertEqual(attrs["delivery_scope"], "main_quad_image")
        self.assertEqual(attrs["ancillary_assets_status"], "not_requested")
        verify_record(self.root, record)

    def test_unknown_catalog_specs_are_preserved_without_guessing(self):
        path, _, _ = self.source()
        metadata = {"datatype": "future-provider-type", "coordinate_system": {"unknown": True},
                    "grid": {"quad_size": "six meters"}, "bands": {"unknown": True}}
        record = self.ingest(path, self.product(mosaic_metadata=metadata))
        self.assertEqual(record["product"]["mosaic_metadata"], metadata)
        self.assertEqual([record["catalog_validation"][key]["status"]
                          for key in ("datatype", "coordinate_system", "quad_size")], ["unknown"] * 3)
        self.assertEqual(record["catalog_validation"]["bands"]["status"], "not_inferred")
        verify_record(self.root, record)


if __name__ == "__main__":
    unittest.main()
