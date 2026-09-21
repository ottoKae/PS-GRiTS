"""Verify the cached Smonth reader, SQL resolver, and freeze P2 settings."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

import imagecodecs.zarr as imagecodecs_zarr
import google_crc32c
import numpy as np
import rasterio
import zarr

from psgrits.b0_archive import IndexCacheLocalStore, ShardIndexCache


POINT_SQL = """SELECT r.*,s.store_path FROM b0_active_representations a
    JOIN b0_representations r USING(representation_id) JOIN b0_stores s USING(store_id)
    WHERE r.series_id=? AND r.quad_id=? AND r.month=? AND r.layout_id=?
      AND r.component='image'"""


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def main(args: argparse.Namespace) -> int:
    imagecodecs_zarr.register_codecs()
    inventory = json.loads((args.root / "protocol" / "source_inventory.json").read_text(encoding="utf-8"))
    candidate = args.root / "candidates" / "smonth"
    uri = (candidate / "operations.sqlite").as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    first = inventory[0]
    layout_id = f"b0_c512_s{first['width']}"
    params = ("431b62a0-eaf9-45e7-acf1-d58278176d52", first["quad_id"],
              first["month"], layout_id)
    query_plan = [tuple(row) for row in db.execute("EXPLAIN QUERY PLAN " + POINT_SQL, params)]
    rows = []
    for source in inventory:
        row_layout = f"b0_c512_s{source['width']}"
        found = [dict(row) for row in db.execute(POINT_SQL,
                 (params[0], source["quad_id"], source["month"], row_layout))]
        if len(found) != 1:
            raise RuntimeError(f"Point resolver returned {len(found)} rows for {source['quad_id']} {source['month']}")
        rows.append((source, found[0]))
    db.close()
    if any("SCAN " in str(step[-1]).upper() for step in query_plan):
        raise RuntimeError(f"Point resolver contains a table scan: {query_plan}")

    cache = ShardIndexCache(64 << 20)
    opened = {}
    checked = mismatches = encoded_chunks_checked = encoded_hash_mismatches = 0
    digest = hashlib.sha256()
    for source, resolved in rows:
        store_path = resolved["store_path"]
        if store_path not in opened:
            store = IndexCacheLocalStore(candidate / store_path, index_cache=cache)
            opened[store_path] = zarr.open_group(store=store, mode="r")["image"]
        group = opened[store_path]
        manifest = json.loads((candidate / resolved["manifest_path"]).read_text(encoding="utf-8"))
        inner_edge = int(source["width"]) // 512
        for band in range(1, 4):
            shard = (candidate / store_path / "image" / f"band_{band}" /
                     f"c.{resolved['slot']}.0.0").read_bytes()
            index_size = inner_edge * inner_edge * 16
            index_bytes, checksum = shard[-index_size - 4:-4], shard[-4:]
            if int.from_bytes(checksum, "little") != google_crc32c.value(index_bytes):
                raise RuntimeError("Shard index CRC32C mismatch")
            index = np.frombuffer(index_bytes, dtype="<u8").reshape(1, inner_edge, inner_edge, 2)
            entries = {(entry["tile_row"], entry["tile_col"]): entry
                       for entry in manifest["chunks"][f"band_{band}"] if "tile_row" in entry}
            for tile_row in range(inner_edge):
                for tile_col in range(inner_edge):
                    offset, length = map(int, index[0, tile_row, tile_col])
                    encoded = shard[offset:offset + length]
                    encoded_chunks_checked += 1
                    encoded_hash_mismatches += int(
                        hashlib.sha256(encoded).hexdigest()
                        != entries[(tile_row, tile_col)]["encoded_sha256"])
        size = min(512, source["height"], source["width"])
        positions = {(0, 0), ((source["height"] - size) // 2, (source["width"] - size) // 2),
                     (source["height"] - size, source["width"] - size)}
        with rasterio.open(source["path"]) as src:
            for row, col in sorted(positions):
                window = rasterio.windows.Window(col, row, size, size)
                expected_bands = src.read(window=window)
                expected_masks = src.read_masks(window=window)
                region = (int(resolved["slot"]), slice(row, row + size), slice(col, col + size))
                for band in range(4):
                    actual_band = np.asarray(group[f"band_{band + 1}"][region])
                    actual_mask = np.asarray(group[f"mask_{band + 1}"][region])
                    mismatches += int(np.count_nonzero(actual_band != expected_bands[band]))
                    mismatches += int(np.count_nonzero(actual_mask != expected_masks[band]))
                    checked += actual_band.size + actual_mask.size
                    digest.update(actual_band.tobytes())
                    digest.update(actual_mask.tobytes())
    if mismatches or encoded_hash_mismatches:
        raise RuntimeError(f"Integrity mismatch: pixels={mismatches}, encoded={encoded_hash_mismatches}")

    args.output.mkdir(parents=True, exist_ok=True)
    integrity = {"state": "passed", "sources": len(rows), "values_checked": checked,
                 "mismatched_values": mismatches, "decoded_sha256": digest.hexdigest(),
                 "encoded_rgb_chunks_checked": encoded_chunks_checked,
                 "encoded_rgb_hash_mismatches": encoded_hash_mismatches,
                 "shared_index_cache": cache.snapshot()}
    write_json(args.output / "integrity_report.json", integrity)
    (args.output / "query_plan.txt").write_text(
        "\n".join(" | ".join(map(str, step)) for step in query_plan) + "\n", encoding="utf-8")
    frozen = {"schema_version": 1, "state": "p2_frozen", "layout": "Smonth",
              "inner_chunks": [1, 512, 512], "shards": "one native Quad-month per array",
              "reader": "ReferenceReader with shared L1.5 shard-index cache",
              "pipeline": "FusedCodecPipeline", "async_concurrency": 1,
              "threading_max_workers": 1, "codec_workers": 1,
              "sharding_coalesce_max_gap_bytes": 1 << 20,
              "sharding_coalesce_max_bytes": 16 << 20,
              "shard_index_location": "end", "chunk_write_order": "Morton",
              "process_index_cache_bytes": 64 << 20,
              "revision_model": "immutable annual base plus sparse month revision",
              "sql_queries_per_point_resolution": 1}
    canonical = json.dumps(frozen, sort_keys=True, separators=(",", ":")).encode()
    frozen["config_sha256"] = hashlib.sha256(canonical).hexdigest()
    write_json(args.output / "frozen_config.json", frozen)
    print(json.dumps({**integrity, "config_sha256": frozen["config_sha256"]}, indent=2))
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--root", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
