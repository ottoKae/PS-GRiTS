"""Extract a frozen Zarr A/B pilot or confirmation set from the full catalog."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from run_pilot import SERIES_ID, STAGE1_KEYS, STAGE2_KEYS


def main(args: argparse.Namespace) -> int:
    requested = STAGE1_KEYS if args.stage == 1 else STAGE2_KEYS
    full = json.loads(args.catalog.read_text(encoding="utf-8"))
    selected = [
        product
        for product in full["products"]
        if (product["quad_id"], product["month"]) in requested
    ]
    found = {(product["quad_id"], product["month"]) for product in selected}
    missing = sorted(requested - found)
    if missing:
        raise RuntimeError(f"Frozen stage {args.stage} sources absent from catalog: {missing}")
    if len(selected) != len(requested):
        raise RuntimeError(f"Catalog contains duplicate frozen stage {args.stage} sources")

    by_mosaic: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for product in selected:
        key = (product["month"], product["mosaic_id"], product["mosaic_name"])
        by_mosaic[key].append(product["quad_id"])
    batch_products = [
        {
            "month": month,
            "mosaic_id": mosaic_id,
            "mosaic_name": mosaic_name,
            "quad_ids": sorted(quad_ids),
        }
        for (month, mosaic_id, mosaic_name), quad_ids in sorted(by_mosaic.items())
    ]
    identity = json.dumps(batch_products, sort_keys=True, separators=(",", ":")).encode()
    plan = {
        "schema_version": 1,
        "series_id": SERIES_ID,
        "extent_kind": "full_quad",
        "products": sorted(selected, key=lambda row: (row["month"], row["quad_id"])),
        "batches": [
            {
                "batch_id": hashlib.sha256(identity).hexdigest()[:20],
                "products": batch_products,
                "quad_months": len(selected),
            }
        ],
        "memberships": [],
        "already_archived_quad_months": 0,
        "note": (
            f"Frozen Zarr A/B stage {args.stage}; direct COG fetch reuses verified receipts."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(selected)} stage {args.stage} Quad-months to {args.output}")
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--catalog", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--stage", type=int, choices=(1, 2), required=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
