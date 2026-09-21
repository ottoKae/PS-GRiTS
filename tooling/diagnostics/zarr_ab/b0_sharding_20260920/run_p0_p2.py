"""Freeze the eight-source B0 pilot, build layouts, and record reference results."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import shutil
import time
from pathlib import Path

import imagecodecs
import rasterio
import zarr

from psgrits.b0_archive import ingest_file, read_rgba, resolve_active


SERIES_ID = "431b62a0-eaf9-45e7-acf1-d58278176d52"
LAYOUTS = {"b0": None, "s1024": 1024, "s2048": 2048, "smonth": "native"}


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def metrics(path: Path) -> dict:
    files = [item for item in path.rglob("*") if item.is_file()]
    return {"bytes": sum(item.stat().st_size for item in files), "files": len(files),
            "directories": sum(item.is_dir() for item in path.rglob("*"))}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main(args: argparse.Namespace) -> int:
    sources = json.loads(args.source_manifest.read_text(encoding="utf-8"))
    if (len(sources) != args.expected_sources
            or len({(row["quad_id"], row["month"]) for row in sources}) != args.expected_sources):
        raise ValueError(f"Expected {args.expected_sources} unique Quad-month sources")
    if args.output.exists():
        raise FileExistsError(f"Use a new P0/P2 output root: {args.output}")
    if shutil.disk_usage(args.output.parent).free < args.min_free_gib * 2**30:
        raise OSError(f"Target has less than {args.min_free_gib} GiB free")
    args.output.mkdir(parents=True)
    inventory = []
    for row in sources:
        source = Path(row["path"])
        if not source.is_file() or source.stat().st_size != int(row["source_bytes"]):
            raise FileNotFoundError(f"Frozen source missing or changed length: {source}")
        actual = sha256(source)
        if actual != row["source_sha256"]:
            raise RuntimeError(f"Frozen source changed SHA256: {source}")
        with rasterio.open(source) as dataset:
            inventory.append({**row, "actual_sha256": actual, "width": dataset.width,
                              "height": dataset.height, "crs": str(dataset.crs),
                              "transform": list(dataset.transform)[:6],
                              "block_shapes": [list(shape) for shape in dataset.block_shapes]})
    inventory.sort(key=lambda row: (row["quad_id"], row["month"]))
    protocol = args.output / "protocol"
    write_json(protocol / "source_inventory.json", inventory)
    frozen = {"schema_version": 1, "state": "p0_frozen", "source_count": len(inventory),
              "source_manifest": str(args.source_manifest),
              "source_manifest_sha256": sha256(args.source_manifest),
              "layouts": args.layout, "min_free_gib": args.min_free_gib,
              "python": platform.python_version(), "zarr": zarr.__version__,
              "imagecodecs": imagecodecs.__version__, "platform": platform.platform()}
    if args.parent_freeze:
        parent = json.loads(args.parent_freeze.read_text(encoding="utf-8"))
        frozen["parent_freeze"] = str(args.parent_freeze)
        frozen["parent_config_sha256"] = parent["config_sha256"]
    write_json(protocol / "frozen_config.json", frozen)

    receipts = []
    for candidate in args.layout:
        if candidate not in LAYOUTS:
            raise ValueError(f"Unknown layout: {candidate}")
        candidate_root = args.output / "candidates" / candidate
        started = time.perf_counter()
        for row in inventory:
            edge = row["width"] if LAYOUTS[candidate] == "native" else LAYOUTS[candidate]
            product = {"series_id": SERIES_ID, "mosaic_id": row["mosaic_id"],
                       "quad_id": row["quad_id"], "month": row["month"]}
            receipt = ingest_file(Path(row["path"]), root=candidate_root, product=product,
                                  expected_sha256=row["source_sha256"], shard_edge=edge)
            resolved = resolve_active(candidate_root, series_id=SERIES_ID, quad_id=row["quad_id"],
                                      month=row["month"], layout_id=receipt["layout_id"])
            with rasterio.open(row["path"]) as source:
                height, width = min(512, source.height), min(512, source.width)
                actual = read_rgba(candidate_root, resolved, 0, 0, height, width)
                expected = source.read((1, 2, 3, 4), window=rasterio.windows.Window(0, 0, width, height))
            if not (actual == expected.transpose(1, 2, 0)).all():
                raise RuntimeError("ReferenceReader differs from the frozen source")
            receipts.append({"candidate": candidate, "month": row["month"],
                             "quad_id": row["quad_id"], **receipt})
        summary = {"candidate": candidate, "elapsed_seconds": time.perf_counter() - started,
                   **metrics(candidate_root)}
        write_json(args.output / "summaries" / f"{candidate}.json", summary)
        print(json.dumps(summary), flush=True)
    fields = sorted({key for row in receipts for key in row})
    with (args.output / "receipts.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(receipts)
    write_json(args.output / "p0_p1_result.json",
               {"state": "reference_passed", "sources": len(inventory), "layouts": args.layout,
                "all_zero_difference": all(row["mismatched_values"] == 0 for row in receipts),
                "note": "No Planet request was made; existing frozen TIFFs were read-only inputs."})
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--source-manifest", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--layout", action="append", choices=tuple(LAYOUTS), required=True)
    result.add_argument("--min-free-gib", type=int, default=100)
    result.add_argument("--expected-sources", type=int, default=8)
    result.add_argument("--parent-freeze", type=Path)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
