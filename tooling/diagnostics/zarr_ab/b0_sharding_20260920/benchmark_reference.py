"""Fresh-process ReferenceReader benchmark with LocalStore I/O counters."""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import statistics
import time
from collections import Counter
from pathlib import Path

import imagecodecs.zarr as imagecodecs_zarr
import numpy as np
import zarr
from zarr.storage import LocalStore

from psgrits.b0_archive import IndexCacheLocalStore, ShardIndexCache


class CountingLocalStore(LocalStore):
    def __init__(self, root: Path):
        super().__init__(root, read_only=True)
        self.counts = Counter()

    def _record(self, key, byte_range, value):
        from zarr.abc.store import SuffixByteRequest
        kind = "metadata" if not str(key).split("/")[-1].startswith("c.") else (
            "index" if isinstance(byte_range, SuffixByteRequest) else "payload")
        self.counts[f"{kind}_fetches"] += 1
        self.counts[f"{kind}_bytes"] += 0 if value is None else len(value)

    async def get(self, key, prototype=None, byte_range=None):
        value = await super().get(key, prototype, byte_range)
        self._record(key, byte_range, value)
        return value

    def get_sync(self, key, *, prototype=None, byte_range=None):
        value = super().get_sync(key, prototype=prototype, byte_range=byte_range)
        self._record(key, byte_range, value)
        return value

    async def get_partial_values(self, prototype, key_ranges):
        key_ranges = list(key_ranges)
        values = await super().get_partial_values(prototype, key_ranges)
        for (key, byte_range), value in zip(key_ranges, values, strict=True):
            self._record(key, byte_range, value)
        return values


class CountingCachedLocalStore(IndexCacheLocalStore):
    """Count physical payload/metadata reads; the base class counts index I/O."""

    def __init__(self, root: Path, *, index_cache: ShardIndexCache):
        super().__init__(root, read_only=True, index_cache=index_cache)
        self.counts = Counter()

    def _record_non_index(self, key, byte_range, value):
        from zarr.abc.store import SuffixByteRequest
        if isinstance(byte_range, SuffixByteRequest):
            return
        kind = "metadata" if not str(key).split("/")[-1].startswith("c.") else "payload"
        self.counts[f"{kind}_fetches"] += 1
        self.counts[f"{kind}_bytes"] += 0 if value is None else len(value)

    async def get(self, key, prototype=None, byte_range=None):
        value = await super().get(key, prototype, byte_range)
        self._record_non_index(key, byte_range, value)
        return value

    def get_sync(self, key, *, prototype=None, byte_range=None):
        value = super().get_sync(key, prototype=prototype, byte_range=byte_range)
        self._record_non_index(key, byte_range, value)
        return value


def summary(values):
    array = np.asarray(values, dtype=float)
    return {"n": len(values), "p50_seconds": statistics.median(values),
            "p95_seconds": float(np.percentile(array, 95)),
            "min_seconds": min(values), "max_seconds": max(values)}


def main(args: argparse.Namespace) -> int:
    imagecodecs_zarr.register_codecs()
    db = sqlite3.connect((args.root / "operations.sqlite").as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    sql = """SELECT r.*,s.store_path FROM b0_active_representations a
        JOIN b0_representations r USING(representation_id) JOIN b0_stores s USING(store_id)
        WHERE r.component='image' ORDER BY r.quad_id,r.month"""
    query_plan = [tuple(row) for row in db.execute("EXPLAIN QUERY PLAN " + sql)]
    started = time.perf_counter()
    rows = [dict(row) for row in db.execute(sql)]
    resolver_seconds = time.perf_counter() - started
    db.close()
    if len(rows) != args.expected_sources:
        raise RuntimeError(f"Expected {args.expected_sources} committed representations, found {len(rows)}")

    pipeline = ("zarr.core.codec_pipeline.FusedCodecPipeline" if args.pipeline == "fused"
                else "zarr.core.codec_pipeline.BatchedCodecPipeline")
    config = {"codec_pipeline.path": pipeline, "codec_pipeline.max_workers": 1,
              "async.concurrency": 1, "threading.max_workers": 1,
              "array.sharding_coalesce_max_gap_bytes": args.max_gap_bytes,
              "array.sharding_coalesce_max_bytes": 16 << 20}
    stores, arrays = {}, {}
    shared_index_cache = ShardIndexCache(args.index_cache_bytes)
    with zarr.config.set(config):
        for row in rows:
            relative = row["store_path"]
            if relative not in stores:
                store = (CountingCachedLocalStore(args.root / relative,
                                                   index_cache=shared_index_cache)
                         if args.index_cache else CountingLocalStore(args.root / relative))
                group = zarr.open_group(store=store, mode="r")["image"]
                stores[relative] = store
                arrays[relative] = [group[f"band_{band}"] for band in range(1, 5)]
        metadata_counts = Counter()
        for store in stores.values():
            metadata_counts.update(store.counts)
            store.counts.clear()

        rng = random.Random(args.seed)
        tasks, raw = {}, {}
        for size in (256, 512, 1024):
            requests = []
            for _ in range(args.requests):
                row = rows[rng.randrange(len(rows))]
                selected = arrays[row["store_path"]]
                requests.append((selected, int(row["slot"]),
                                 rng.randrange(selected[0].shape[1] - size + 1),
                                 rng.randrange(selected[0].shape[2] - size + 1)))
            times = []
            for selected, slot, y, x in requests:
                before = time.perf_counter()
                rgba = np.stack([np.asarray(array[slot, y:y + size, x:x + size]) for array in selected], axis=-1)
                if rgba.shape != (size, size, 4):
                    raise RuntimeError("Unexpected RGBA shape")
                times.append(time.perf_counter() - before)
            tasks[f"rgba_{size}"] = summary(times)
            raw[f"rgba_{size}"] = times

        model_times = []
        for _ in range(args.model_rounds):
            request = []
            for _ in range(16):
                row = rows[rng.randrange(len(rows))]
                selected = arrays[row["store_path"]]
                request.append((selected, int(row["slot"]),
                                rng.randrange(selected[0].shape[1] - 256 + 1),
                                rng.randrange(selected[0].shape[2] - 256 + 1)))
            before = time.perf_counter()
            batch = np.stack([np.stack([np.asarray(array[slot, y:y + 256, x:x + 256])
                                        for array in selected[:3]], axis=0)
                              for selected, slot, y, x in request]).astype(np.float32) / 255.0
            if batch.shape != (16, 3, 256, 256):
                raise RuntimeError("Unexpected model batch shape")
            model_times.append(time.perf_counter() - before)
        tasks["model_rgb_nchw_16x256"] = summary(model_times)
        raw["model_rgb_nchw_16x256"] = model_times

        series_workloads = {}
        if args.long_series:
            by_quad = {}
            for row in rows:
                by_quad.setdefault(row["quad_id"], []).append(row)
            for months in (12, 32):
                runs = []
                for group in by_quad.values():
                    current = []
                    for row in sorted(group, key=lambda value: value["month"]):
                        ordinal = int(row["month"][:4]) * 12 + int(row["month"][5:]) - 1
                        previous = (int(current[-1]["month"][:4]) * 12
                                    + int(current[-1]["month"][5:]) - 1) if current else None
                        if current and ordinal != previous + 1:
                            runs.append(current)
                            current = []
                        current.append(row)
                    if current:
                        runs.append(current)
                eligible = [run for run in runs if len(run) >= months]
                if not eligible:
                    raise RuntimeError(f"No real Quad has {months} months")
                if months == 12:
                    sequence = min(eligible, key=len)[:months]
                else:
                    sequence = max(eligible, key=len)[:months]
                min_height = min(arrays[row["store_path"]][0].shape[1] for row in sequence)
                min_width = min(arrays[row["store_path"]][0].shape[2] for row in sequence)
                times = []
                for _ in range(args.sequence_rounds):
                    y = rng.randrange(min_height - 256 + 1)
                    x = rng.randrange(min_width - 256 + 1)
                    before = time.perf_counter()
                    tensor = np.stack([
                        np.stack([np.asarray(arrays[row["store_path"]][band]
                                             [int(row["slot"]), y:y + 256, x:x + 256])
                                  for band in range(3)], axis=0)
                        for row in sequence], axis=0).astype(np.float32) / 255.0
                    if tensor.shape != (months, 3, 256, 256):
                        raise RuntimeError("Unexpected temporal model tensor shape")
                    times.append(time.perf_counter() - before)
                name = f"model_rgb_ntchw_{months}x256"
                tasks[name] = summary(times)
                raw[name] = times
                series_workloads[name] = {"quad_id": sequence[0]["quad_id"],
                                          "first_month": sequence[0]["month"],
                                          "last_month": sequence[-1]["month"],
                                          "months": len(sequence)}

    io_counts = Counter()
    for store in stores.values():
        io_counts.update(store.counts)
    index_cache = shared_index_cache.snapshot() if args.index_cache else {}
    if args.index_cache:
        io_counts["index_fetches"] = index_cache["fetches"]
        io_counts["index_bytes"] = index_cache["fetch_bytes"]
    result = {"candidate": args.root.name, "round": args.round,
              "reader": "reference_index_cache" if args.index_cache else "reference",
              "pipeline": args.pipeline, "seed": args.seed, "resolver_seconds": resolver_seconds,
              "query_plan": query_plan, "metadata_open_io": dict(metadata_counts),
              "data_io": dict(io_counts), "index_cache": dict(index_cache),
              "tasks": tasks, "raw_seconds": raw, "series_workloads": series_workloads,
              "config": config}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"candidate": args.root.name, "round": args.round, "tasks": tasks,
                      "data_io": dict(io_counts)}), flush=True)
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--root", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--round", required=True)
    result.add_argument("--pipeline", choices=("fused", "batched"), default="fused")
    result.add_argument("--seed", type=int, default=20260920)
    result.add_argument("--requests", type=int, default=100)
    result.add_argument("--model-rounds", type=int, default=20)
    result.add_argument("--max-gap-bytes", type=int, default=1 << 20)
    result.add_argument("--index-cache", action="store_true")
    result.add_argument("--index-cache-bytes", type=int, default=64 << 20)
    result.add_argument("--expected-sources", type=int, default=8)
    result.add_argument("--long-series", action="store_true")
    result.add_argument("--sequence-rounds", type=int, default=20)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
