"""Freeze a deterministic, stratified 64-source B0 compatibility canary."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from psgrits.quads import _batch


STRATA = (("2016", "2016-01", "2016-12", 10),
          ("2017_transition", "2017-01", "2017-12", 10),
          ("2018_2020", "2018-01", "2020-12", 12),
          ("2021_2023", "2021-01", "2023-12", 12),
          ("2024_2026", "2024-01", "2026-12", 20))


def diverse(rows: list[dict], count: int) -> list[dict]:
    groups = defaultdict(list)
    for row in rows:
        groups[row["quad_id"]].append(row)
    for values in groups.values():
        values.sort(key=lambda row: (row["month"], row["mosaic_id"]))
    selected = []
    keys = sorted(groups, key=lambda key: hashlib.sha256(key.encode()).hexdigest())
    while len(selected) < count and keys:
        next_keys = []
        for key in keys:
            if groups[key] and len(selected) < count:
                selected.append(groups[key].pop(len(groups[key]) // 2))
            if groups[key]:
                next_keys.append(key)
        keys = next_keys
    if len(selected) != count:
        raise RuntimeError(f"Stratum contains only {len(selected)} eligible products; need {count}")
    return selected


def main(args: argparse.Namespace) -> int:
    source = json.loads(args.full_plan.read_text(encoding="utf-8"))
    prior = json.loads(args.prior_sources.read_text(encoding="utf-8"))
    excluded = {(row["mosaic_id"], row["quad_id"]) for row in prior}
    products = [{**row, "month": row.get("month") or row.get("period_start", "")[:7]}
                for row in source["products"]
                if (row["mosaic_id"], row["quad_id"]) not in excluded]
    chosen = []
    for name, start, end, count in STRATA:
        rows = [row for row in products if start <= row["month"] <= end]
        chosen.extend([{**row, "canary_stratum": name} for row in diverse(rows, count)])
    chosen.sort(key=lambda row: (row["month"], row["quad_id"], row["mosaic_id"]))
    keys = {(row["mosaic_id"], row["quad_id"]) for row in chosen}
    if len(chosen) != 64 or len(keys) != 64:
        raise RuntimeError("Canary must contain exactly 64 unique Quad-month sources")
    by_mosaic = defaultdict(list)
    for row in chosen:
        by_mosaic[(row["month"], row["mosaic_id"], row["mosaic_name"])].append(row["quad_id"])
    batch_products = [{"month": month, "mosaic_id": mosaic_id, "mosaic_name": mosaic_name,
                       "quad_ids": sorted(quad_ids)}
                      for (month, mosaic_id, mosaic_name), quad_ids in sorted(by_mosaic.items())]
    plan = {"schema_version": 1, "series_id": source["series_id"], "extent_kind": "full_quad",
            "products": [{key: value for key, value in row.items() if key != "canary_stratum"}
                         for row in chosen],
            "batches": [_batch(batch_products)],
            "memberships": [row for row in source.get("memberships", [])
                            if (row["mosaic_id"], row["quad_id"]) in keys],
            "canary": {"state": "frozen_not_executed", "source_count": 64,
                       "per_asset_limit_mib": 64, "hard_source_byte_upper_bound": 64 * 64 * 2**20,
                       "expected_source_bytes_from_48_source_median": 64 * 18_934_363,
                       "excluded_previously_seen_sources": len(excluded),
                       "strata": [{"name": name, "start": start, "end": end, "count": count}
                                  for name, start, end, count in STRATA]}}
    encoded = json.dumps(plan, ensure_ascii=False, indent=2) + "\n"
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "quad_plan.json").write_text(encoded, encoding="utf-8")
    plan["canary"]["plan_sha256"] = hashlib.sha256(encoded.encode()).hexdigest()
    (args.output / "canary_protocol.json").write_text(
        json.dumps(plan["canary"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (args.output / "sources.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        fields = ["canary_stratum", "month", "mosaic_id", "quad_id", "mosaic_name"]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(chosen)
    print(json.dumps({"sources": len(chosen), "quads": len({row['quad_id'] for row in chosen}),
                      "mosaics": len(by_mosaic), **plan["canary"]}, indent=2))
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--full-plan", type=Path, required=True)
    result.add_argument("--prior-sources", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
