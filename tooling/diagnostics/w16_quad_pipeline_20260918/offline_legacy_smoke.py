"""Read existing W16 clipped delivery in RAM to test the writer; never label it a full quad."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import rasterio
import zarr
from rasterio.io import MemoryFile

from psgrits.cube import _fill_raster
from psgrits.core import write_json


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--order", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads((args.order / "manifest.json").read_text(encoding="utf-8"))
    expected = {entry["path"]: entry for entry in manifest["files"]}
    selected = {}
    for path in expected:
        if path.endswith("_quad_clip.tif"):
            selected["image"] = path
        elif path.endswith("_ortho_udm2_clip.tif"):
            selected["udm2"] = path
        elif path.endswith("_ortho_udm_clip.tif"):
            selected["legacy_udm"] = path
        elif path.endswith("_provenance_raster_clip.tif"):
            selected["sourcetrace"] = path
    if "image" not in selected or not ({"udm2", "legacy_udm"} & selected.keys()):
        raise ValueError("Expected existing clipped image and a quality raster")
    args.output.mkdir(parents=True, exist_ok=True)
    cube_path = args.output / "legacy_clip_writer_smoke.zarr"
    group = zarr.open_group(str(cube_path), mode="w", zarr_format=3)
    group.attrs.update({"extent_kind": "legacy_clip_fixture", "full_quad": False,
                        "purpose": "W16 MemoryFile/Zarr writer verification only"})
    assets = {}
    for component, relative in selected.items():
        entry = expected[relative]
        sha = hashlib.sha256()
        with MemoryFile() as memory:
            with (args.order / relative).open("rb") as source:
                while block := source.read(1024 * 1024):
                    sha.update(block)
                    memory.write(block)
            if sha.hexdigest().lower() != entry["digests"]["sha256"].lower():
                raise RuntimeError(f"Existing provider checksum mismatch: {relative}")
            with memory.open() as raster:
                detail = _fill_raster(raster, group, component, 0, 1, chunk_size=512)
                assets[component] = {"source_path": relative, "source_bytes": entry["size"],
                                     "source_sha256": sha.hexdigest(),
                                     "shape": [raster.count, raster.height, raster.width],
                                     "grid_id": detail["grid_id"],
                                     "windows_verified": sum(len(value) for value in detail["window_hashes"].values())}
    zarr_bytes = sum(path.stat().st_size for path in cube_path.rglob("*") if path.is_file())
    report = {"status": "verified", "extent_kind": "legacy_clip_fixture", "full_quad": False,
              "source_order": args.order.name, "source_assets": assets,
              "quality_schema": "udm2" if "udm2" in selected else "legacy_udm_not_udm2",
              "zarr_bytes": zarr_bytes,
              "new_tiff_files": [str(path) for path in args.output.rglob("*.tif")],
              "limitation": "Existing clipped files validate conversion only; raw Quad order remains untested."}
    write_json(args.output / "offline_smoke_report.json", report)
    if report["new_tiff_files"]:
        raise RuntimeError("Smoke output unexpectedly contains a TIFF")
    print(json.dumps({"report": str(args.output / "offline_smoke_report.json"),
                      "zarr_bytes": zarr_bytes, "assets": list(assets)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
