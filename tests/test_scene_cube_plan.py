import copy
import csv
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
import rasterio
from affine import Affine
from pyproj import Transformer
from shapely.geometry import box, mapping
from shapely.ops import transform as transform_geometry

from psgrits.resource_guard import BudgetExceeded, TransferBudget
from psgrits.scene_archive import SceneArchive, build_plan
from psgrits.scene_cube_plan import (
    _grid, build_cube_plan, cube_product_id, grid_tiles, normalize_grid_spec, prepare_grid_spec,
    preflight_grid, read_source_header, slice_identity, tile_address, validate_cube_plan,
)
from psgrits.scene_index import publish_snapshot, read_snapshot
from psgrits.scene_products import digest


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def add_observation(archive, scene_id, value=1):
    """Small real GeoTIFF/UDM source; no Planet credentials or mock raster reader."""
    transform = Affine(3, 0, 500000, 0, -3, 1000000)
    payloads = {}
    for role in ("image", "quality"):
        data = np.zeros((8, 8, 9), dtype="uint8" if role == "quality" else "uint16")
        if role == "quality":
            data[0], data[6] = 1, 100
        else:
            data[:] = value
        with rasterio.io.MemoryFile() as memory:
            with memory.open(driver="GTiff", width=9, height=8, count=8, dtype=data.dtype,
                             crs="EPSG:32617", transform=transform) as output:
                output.write(data)
            payloads[role] = (memory.read(), f"{scene_id}_{role}.tif",
                              "ortho_udm2" if role == "quality" else "ortho_analytic_8b_sr")
    payloads["xml"] = (b"<root/>", f"{scene_id}.xml", "ortho_analytic_8b_xml")
    payloads["metadata"] = (json.dumps({"id": scene_id, "properties": {
        "acquired": "2025-01-10T10:00:00Z", "instrument": "PSB.SD"}}).encode(), f"{scene_id}.json", None)
    budget = TransferBudget(archive.root, canary_id="cube-fixture", budget_bytes=100 << 20)
    roles = {}
    for role, (payload, filename, asset_type) in payloads.items():
        record = archive.receive_object(io.BytesIO(payload), budget=budget, source_key=f"{scene_id}/{role}/{value}",
                                        original_filename=filename, media_type=None, expected_size=len(payload),
                                        expected_sha256=None, max_asset_bytes=1 << 20, min_free_gib=0)
        asset = archive.register_asset(scene_id=scene_id, role=role, asset_type=asset_type,
                                       processing={"extent_mode": "full_scene"}, object_record=record,
                                       original_filename=filename, media_type=None, profile="sr8")
        roles[role] = asset["asset_id"]
    return archive.commit_observation(scene_id=scene_id, profile="sr8",
                                      processing={"extent_mode": "full_scene"}, roles=roles)


def source_fixture(folder, downloaded=(1, 2)):
    root = folder / "source"
    aois, windows, candidates = (folder / name for name in ("aois.geojson", "windows.csv", "candidates.csv"))
    polygon = transform_geometry(Transformer.from_crs(32617, 4326, always_xy=True).transform,
                                 box(500001, 999977, 500026, 999999))
    aois.write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature",
                    "properties": {"plot_id": "p1", "aoi_id": "a1"}, "geometry": mapping(polygon)}]}), "utf-8")
    write_csv(windows, [{"window_id": window, "plot_id": "p1", "source_kind": "scenes",
                        "start_date": "2025-01-01", "end_date": "2025-01-31", "event_id": "e1"}
                       for window in ("w1", "w2")])
    write_csv(candidates, [{"candidate_id": f"c{index}", "window_ids": "w1;w2", "plot_id": "p1",
                           "aoi_id": "a1", "source_kind": "scenes", "source_id": f"scene-{index}",
                           "selected": "true", "selection_reason": "fixture"} for index in (1, 2)])
    plan, _ = build_plan(candidates=candidates, windows=windows, aois=aois, root=root,
                        profile="sr8", budget_bytes=1 << 20, max_asset_bytes=1 << 18, min_free_gib=0)
    archive = SceneArchive(root)
    for index in downloaded:
        add_observation(archive, f"scene-{index}", index)
    publish_snapshot(archive)
    grid = {"kind": "explicit", "crs": "EPSG:32617", "transform": [3, 0, 500000, 0, -3, 1000000],
            "width": 9, "height": 8}
    return root, plan, grid


class SceneCubePlanTest(unittest.TestCase):
    def test_complete_aoi_admission_and_fixed_ownership(self):
        spec = prepare_grid_spec({"kind": "utm", "crs": "EPSG:32617"})
        report = preflight_grid(spec, [box(-81.1, 8.9, -80.9, 9.1)])
        self.assertEqual(spec["purpose"], "analysis")
        self.assertEqual(spec["applicability"]["bounds_wgs84"], [-84, 0, -78, 84])
        self.assertEqual(spec["applicability"]["crs_area_of_use_wgs84"], [-84, 0, -78, 84])
        self.assertGreater(len(report["scale_samples"]), 16)
        self.assertTrue(all(abs(row["parallel_scale"] - .9996) < .00001 for row in report["scale_samples"]))
        another = preflight_grid(spec, [box(-83, 10, -82, 11)])
        self.assertEqual(report["applicability"], another["applicability"])
        for polygon in (box(-78.1, 9, -77.99, 10), box(-82, -.1, -81, 1), box(-82, 83, -81, 85)):
            with self.assertRaises(ValueError):
                preflight_grid(spec, [polygon])
        with self.assertRaisesRegex(ValueError, "hemisphere"):
            preflight_grid(prepare_grid_spec({"kind": "utm", "crs": "EPSG:32717"}), [box(-82, 1, -81, 2)])
        for epsg, polygon in ((32632, box(7, 60, 8, 61)), (32633, box(14, 74, 15, 75))):
            with self.assertRaisesRegex(ValueError, "exceptions"):
                preflight_grid(prepare_grid_spec({"kind": "utm", "crs": f"EPSG:{epsg}"}), [polygon])
        with self.assertRaisesRegex(ValueError, "antimeridian"):
            preflight_grid(spec, [box(-179, 1, 179, 2)])

    def test_explicit_purpose_and_verified_basemap_reference(self):
        from psgrits.basemap_archive import ingest_basemap
        from psgrits.scene_archive import file_sha256
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            source, original, grid = source_fixture(folder)
            custom = prepare_grid_spec(grid)
            self.assertEqual(custom["purpose"], "experimental")
            with self.assertRaisesRegex(ValueError, "experimental"):
                prepare_grid_spec({**grid, "purpose": "analysis"})
            with self.assertRaisesRegex(ValueError, "verification"):
                prepare_grid_spec({**grid, "basemap_reference": {"quad_id": "fabricated"}})
            image = next(row for row in read_snapshot(source)[2]["assets"] if row["role"] == "image")
            image_path = source / image["relative_path"]
            basemap = folder / "basemap"
            record = ingest_basemap(image_path, root=basemap, product={"product_id": "fixture",
                                     "mosaic_id": "mosaic", "quad_id": "quad"},
                                     expected_sha256=file_sha256(image_path), chunk_size=4)
            verified = prepare_grid_spec(basemap_root=basemap, basemap_representation_id=record["representation_id"])
            self.assertEqual(verified["purpose"], "comparison")
            self.assertEqual(verified["transform"], custom["transform"])
            self.assertNotEqual(_grid(verified)["grid_family_id"], _grid(custom)["grid_family_id"])
            with self.assertRaisesRegex(ValueError, "verification"):
                build_cube_plan(source_root=source, root=folder / "cube", source_plan_id=original["plan_id"],
                                grid_spec=verified, min_free_gib=0)
            plan, _ = build_cube_plan(source_root=source, root=folder / "cube", source_plan_id=original["plan_id"],
                                     grid_spec=verified, basemap_root=basemap,
                                     basemap_representation_id=record["representation_id"], min_free_gib=0)
            self.assertEqual(plan["preflight"]["purpose"], "comparison")
            wrong = {**verified, "transform": [3, 0, 500001, 0, -3, 1000000]}
            with self.assertRaisesRegex(ValueError, "differs"):
                prepare_grid_spec(wrong, basemap_root=basemap, basemap_representation_id=record["representation_id"])
            # Verification reads the immutable native segment, rather than trusting a copied JSON reference.
            import zarr
            group = zarr.open_group(str(basemap / record["store_path"]), mode="r+")
            group["image"]["band_1"][0, 0, 0] += 1
            with self.assertRaises(ValueError):
                prepare_grid_spec(basemap_root=basemap, basemap_representation_id=record["representation_id"])

    def test_partial_download_subset_and_legacy_plan_compatibility(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            source, original, grid = source_fixture(folder, downloaded=(1,))
            options = {"source_root": source, "root": folder / "cube", "source_plan_id": original["plan_id"],
                       "grid_spec": grid, "chunk_size": 4, "min_free_gib": 0}
            observation = read_snapshot(source)[2]["observations"][0]["observation_id"]
            with self.assertRaisesRegex(ValueError, "finish the source download"):
                build_cube_plan(**options)
            plan, _ = build_cube_plan(**options, observation_ids=[observation])
            self.assertEqual(plan["source_selection"], {"mode": "observation-subset", "observation_ids": [observation]})
            self.assertEqual(plan["preflight"]["source_target_relations"][0]["relation"], "integer-aligned-overlap")
            shifted, _ = build_cube_plan(**{**options, "grid_spec": {**grid, "transform": [3, 0, 500001.5, 0, -3, 1000000]}},
                                         observation_ids=[observation])
            self.assertTrue(shifted["preflight"]["source_target_relations"][0]["resampling_required"])
            self.assertEqual(shifted["preflight"]["source_target_relations"][0]["target_origin_in_source_pixels"], [.5, 0])
            for selection in ([], [observation, observation], ["f" * 64]):
                with self.assertRaises(ValueError):
                    build_cube_plan(**options, observation_ids=selection)
            outsider = add_observation(SceneArchive(source), "scene-outside-plan", 3)
            publish_snapshot(SceneArchive(source))
            with self.assertRaisesRegex(ValueError, "active member"):
                build_cube_plan(**options, observation_ids=[outsider])
            legacy = copy.deepcopy(plan)
            legacy["schema_version"] = 1
            del legacy["preflight"], legacy["source_selection"]
            legacy["grid_spec"] = normalize_grid_spec(grid)
            legacy["grids"] = {key: _grid(legacy["grid_spec"]) for key in legacy["grids"]}
            old_ids = {}
            for item in legacy["slices"]:
                source_row, target = legacy["sources"][item["source_observation_id"]], legacy["grids"][item["target_grid_id"]]
                new_id = slice_identity(source_row, target, legacy["processing"])
                old_ids[item["slice_id"]] = new_id
                item.update(slice_id=new_id, cube_product_id=cube_product_id(source_row, target, legacy["processing"]))
            for member in legacy["memberships"]:
                member["slice_id"] = old_ids[member["slice_id"]]
            legacy["plan_id"] = digest({k: v for k, v in legacy.items() if k not in {"plan_id", "created_utc"}})
            validate_cube_plan(legacy)
            self.assertNotEqual(legacy["slices"][0]["cube_product_id"], plan["slices"][0]["cube_product_id"])

    def test_self_contained_tiff_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image.tif"
            with rasterio.open(path, "w", driver="GTiff", width=2, height=2, count=1,
                               dtype="uint16", crs="EPSG:32617", transform=Affine(3, 0, 500000, 0, -3, 1000000)) as src:
                src.write(np.ones((1, 2, 2), dtype="uint16"))
            self.assertEqual(read_source_header(path)["bands"][0]["unit"], None)
            with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=False):
                with rasterio.open(path, "r+") as src:
                    src.write_mask(np.array([[255, 255], [255, 0]], dtype="uint8"))
            self.assertTrue(path.with_suffix(".tif.msk").exists())
            with self.assertRaisesRegex(ValueError, "self-contained"):
                read_source_header(path)

    def test_fixed_grid_negative_and_border_ownership(self):
        spec = normalize_grid_spec({"kind": "utm", "crs": "EPSG:32617", "resolution": 3, "tile_size": 4})
        self.assertEqual(tile_address(0, 0, spec), (0, -1))
        self.assertEqual(tile_address(-0.1, 0.1, spec), (-1, 0))
        self.assertEqual(tile_address(-12, -12, spec), (-1, -2))
        selected = grid_tiles(spec, box(0, 0, 12, 12))
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["tile_id"], "0_0")
        self.assertEqual(selected, grid_tiles(spec, box(1, 1, 11, 11)))
        neighbors = grid_tiles(spec, box(-1, -1, 1, 1))
        self.assertEqual({grid["tile_id"] for grid in neighbors}, {"-1_-1", "-1_0", "0_-1", "0_0"})
        with self.assertRaises(BudgetExceeded):
            grid_tiles(spec, box(-1200, -1200, 1200, 1200), max_tiles=2)
        for bad in ({"kind": "utm", "crs": "EPSG:3857"},
                    {"kind": "utm", "crs": "EPSG:32617", "resolution": float("nan")},
                    {"kind": "explicit", "crs": "EPSG:32617", "transform": [3, .1, 0, 0, -3, 0],
                     "width": 8, "height": 8}):
            with self.assertRaises(ValueError):
                normalize_grid_spec(bad)

    def test_plan_freezes_snapshot_deduplicates_memberships_and_survives_relocation(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            source, original, grid = source_fixture(folder)
            options = {"source_root": source, "root": folder / "cube", "source_plan_id": original["plan_id"],
                       "grid_spec": grid, "chunk_size": 4, "min_free_gib": 0}
            plan, path = build_cube_plan(**options)
            validate_cube_plan(plan)
            self.assertEqual(len(plan["sources"]), 2)
            self.assertEqual(len(plan["slices"]), 2)
            self.assertEqual(len(plan["memberships"]), 4)
            self.assertEqual(len({item["cube_product_id"] for item in plan["slices"]}), 1)
            self.assertEqual(len({item["acquired_utc"] for item in plan["sources"].values()}), 1)
            self.assertEqual(build_cube_plan(**options)[0], plan)
            self.assertEqual(json.loads(path.read_text("utf-8")), plan)
            relocated = folder / "relocated"
            shutil.copytree(source, relocated)
            self.assertEqual(build_cube_plan(**{**options, "source_root": relocated, "root": folder / "cube-copy"})[0]["plan_id"], plan["plan_id"])
            budget_change = build_cube_plan(**{**options, "max_output_bytes": 9 << 30})[0]
            self.assertNotEqual(budget_change["plan_id"], plan["plan_id"])
            self.assertEqual(budget_change["slices"], plan["slices"])
            archive = SceneArchive(source)
            add_observation(archive, "scene-1", 10)
            publish_snapshot(archive)
            self.assertEqual(build_cube_plan(**{**options, "snapshot": plan["source_snapshot"]})[0], plan)
            changed = build_cube_plan(**options)[0]
            self.assertEqual(len(set(changed["sources"]) & set(plan["sources"])), 1)
            self.assertEqual(len(changed["slices"]), 2)
            with self.assertRaises(BudgetExceeded):
                build_cube_plan(**{**options, "max_output_bytes": 1})
            bad = copy.deepcopy(plan)
            bad["grids"][next(iter(bad["grids"]))]["transform"][2] += 1
            with self.assertRaisesRegex(ValueError, "identity"):
                validate_cube_plan(bad)
            bad = copy.deepcopy(plan)
            bad["budget"]["estimated_output_bytes"] = 1
            bad["plan_id"] = digest({k: v for k, v in bad.items() if k not in {"plan_id", "created_utc"}})
            with self.assertRaisesRegex(ValueError, "estimate"):
                validate_cube_plan(bad)
            bad = copy.deepcopy(plan)
            bad["source_snapshot"] = "../outside"
            bad["plan_id"] = digest({k: v for k, v in bad.items() if k not in {"plan_id", "created_utc"}})
            with self.assertRaisesRegex(ValueError, "Unsafe"):
                validate_cube_plan(bad)
            with self.assertRaisesRegex(ValueError, "separate"):
                build_cube_plan(**{**options, "root": source})
            source_a = next(iter(plan["sources"].values()))
            target = next(iter(plan["grids"].values()))
            product = cube_product_id(source_a, target, plan["processing"])
            for key, value in (("scale", .0001), ("unit", "reflectance"), ("dtype", "uint8")):
                source_b = copy.deepcopy(source_a)
                source_b["header"]["bands"][0][key] = value
                self.assertNotEqual(product, cube_product_id(source_b, target, plan["processing"]))
            aoi = source / "inputs" / original["input_id"] / "download_aois.geojson"
            aoi.write_text("{}", "utf-8")
            with self.assertRaisesRegex(ValueError, "AOI hash"):
                build_cube_plan(**options)


if __name__ == "__main__":
    unittest.main()
