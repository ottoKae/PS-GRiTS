"""Exercise idempotence, sparse revision isolation, and writer recovery."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import rasterio

from psgrits.b0_archive import ingest_file, read_rgba, resolve_active


SERIES_ID = "431b62a0-eaf9-45e7-acf1-d58278176d52"


class InjectedFailure(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_hashes(path: Path) -> dict[str, str]:
    return {item.relative_to(path).as_posix(): sha256(item)
            for item in sorted(path.rglob("*")) if item.is_file()}


def product(source: dict, mosaic_id: str | None = None) -> dict:
    return {"series_id": SERIES_ID, "mosaic_id": mosaic_id or source["mosaic_id"],
            "quad_id": source["quad_id"], "month": source["month"]}


def compare_window(root: Path, source: dict, receipt: dict) -> int:
    resolved = resolve_active(root, series_id=SERIES_ID, quad_id=source["quad_id"],
                              month=source["month"], layout_id=receipt["layout_id"])
    with rasterio.open(source["path"]) as dataset:
        expected = dataset.read((1, 2, 3, 4), window=rasterio.windows.Window(0, 0, 512, 512))
    actual = read_rgba(root, resolved, 0, 0, 512, 512)
    return int(np.count_nonzero(actual != expected.transpose(1, 2, 0)))


def main(args: argparse.Namespace) -> int:
    inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
    source = min(inventory, key=lambda row: int(row["source_bytes"]))
    source_path = Path(source["path"])
    edge = int(source["width"])
    results = []
    for stage in ("after_stage_write", "after_verify", "after_publish", "after_sql_commit"):
        root = args.output / "faults" / stage

        def fail(point, expected=stage):
            if point == expected:
                raise InjectedFailure(point)

        observed = None
        try:
            ingest_file(source_path, root=root, product=product(source),
                        expected_sha256=source["source_sha256"], shard_edge=edge,
                        _fault_inject=fail)
        except InjectedFailure as error:
            observed = str(error)
        if observed != stage:
            raise RuntimeError(f"Fault {stage} was not observed")
        receipt = ingest_file(source_path, root=root, product=product(source),
                              expected_sha256=source["source_sha256"], shard_edge=edge)
        resolved = resolve_active(root, series_id=SERIES_ID, quad_id=source["quad_id"],
                                  month=source["month"], layout_id=f"b0_c512_s{edge}")
        mismatches = compare_window(root, source, {"layout_id": f"b0_c512_s{edge}"})
        abandoned = list((root / "staging").glob("*.zarr")) if (root / "staging").exists() else []
        results.append({"fault": stage, "resume_status": receipt["status"],
                        "active_representation_id": resolved["representation_id"],
                        "window_mismatches": mismatches,
                        "abandoned_staging_stores": len(abandoned)})

    revision_root = args.output / "revision"
    base = ingest_file(source_path, root=revision_root, product=product(source),
                       expected_sha256=source["source_sha256"], shard_edge=edge)
    base_path = revision_root / base["store_path"]
    before = tree_hashes(base_path)
    modified = args.output / "inputs" / source_path.name
    modified.parent.mkdir(parents=True, exist_ok=True)
    with source_path.open("rb") as source_handle, modified.open("wb") as target_handle:
        for block in iter(lambda: source_handle.read(1 << 20), b""):
            target_handle.write(block)
        target_handle.write(b"\x00")
    modified_sha = sha256(modified)
    revised = ingest_file(modified, root=revision_root,
                          product=product(source, source["mosaic_id"] + "-synthetic-revision"),
                          expected_sha256=modified_sha, shard_edge=edge)
    after = tree_hashes(base_path)
    active = resolve_active(revision_root, series_id=SERIES_ID, quad_id=source["quad_id"],
                            month=source["month"], layout_id=revised["layout_id"])
    revision_result = {"kind": "synthetic_source-byte revision with identical decoded pixels",
                       "base_unchanged": before == after,
                       "base_store_path": base["store_path"],
                       "revision_store_path": revised["store_path"],
                       "active_is_revision": active["representation_id"] == revised["representation_id"],
                       "window_mismatches": compare_window(revision_root, source, revised)}
    passed = (all(row["window_mismatches"] == 0 and row["abandoned_staging_stores"] == 0
                  for row in results)
              and revision_result["base_unchanged"] and revision_result["active_is_revision"]
              and revision_result["window_mismatches"] == 0)
    report = {"state": "passed" if passed else "failed", "source": source,
              "fault_recovery": results, "revision": revision_result,
              "note": "No Planet request was made; the source TIFF was read-only."}
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "lifecycle_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if passed else 1


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--inventory", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
