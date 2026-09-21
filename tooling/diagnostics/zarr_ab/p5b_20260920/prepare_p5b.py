"""Freeze the cumulative 1,000-source P5b plan without downloading data."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import math
import platform
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from psgrits.quads import _batch, load_plan


ERAS = (
    ("2016", "2016-01", "2016-12"),
    ("2017_transition", "2017-01", "2017-12"),
    ("2018_2020", "2018-01", "2020-12"),
    ("2021_2023", "2021-01", "2023-12"),
    ("2024_2026", "2024-01", "2026-12"),
)
SOURCE_FIELDS = (
    "source_key", "series_id", "mosaic_id", "quad_id", "month", "mosaic_name",
    "disposition", "qualification_evidence", "source_sha256", "source_bytes",
    "representation_id", "archive_location", "source_location", "stratum",
    "planned_batch_index", "planned_batch_id",
)


def canonical_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_key(row: dict) -> str:
    return "|".join(str(row[key]) for key in ("series_id", "mosaic_id", "quad_id", "month"))


def era_for(month: str) -> str:
    for name, start, end in ERAS:
        if start <= month <= end:
            return name
    raise ValueError(f"Month outside frozen era ranges: {month}")


def largest_remainder_quotas(counts: dict[str, int], target: int) -> dict[str, int]:
    total = sum(counts.values())
    if target < 0 or target > total:
        raise ValueError(f"Cannot select {target} sources from {total}")
    if not total:
        return {name: 0 for name in counts}
    exact = {name: target * count / total for name, count in counts.items()}
    quotas = {name: math.floor(value) for name, value in exact.items()}
    for name in sorted(counts, key=lambda item: (-(exact[item] - quotas[item]), item))[:target - sum(quotas.values())]:
        quotas[name] += 1
    return quotas


def diverse(rows: list[dict], count: int) -> list[dict]:
    """Choose deterministically while rotating across Quad IDs."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        groups[row["quad_id"]].append(row)
    for values in groups.values():
        values.sort(key=lambda row: hashlib.sha256(source_key(row).encode()).hexdigest())
    quad_ids = sorted(groups, key=lambda value: hashlib.sha256(value.encode()).hexdigest())
    chosen: list[dict] = []
    while len(chosen) < count and quad_ids:
        remaining = []
        for quad_id in quad_ids:
            if groups[quad_id] and len(chosen) < count:
                chosen.append(groups[quad_id].pop(0))
            if groups[quad_id]:
                remaining.append(quad_id)
        quad_ids = remaining
    if len(chosen) != count:
        raise RuntimeError(f"Selected {len(chosen)} sources; expected {count}")
    return chosen


def build_batches(rows: list[dict], batch_size: int) -> tuple[list[dict], dict[str, tuple[int, str]]]:
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    batches = []
    assignments: dict[str, tuple[int, str]] = {}
    for index, offset in enumerate(range(0, len(rows), batch_size), start=1):
        chunk = rows[offset:offset + batch_size]
        grouped: dict[tuple[str, str, str], list[str]] = defaultdict(list)
        for row in chunk:
            grouped[(row["month"], row["mosaic_id"], row["mosaic_name"])].append(row["quad_id"])
        products = [{"month": month, "mosaic_id": mosaic_id, "mosaic_name": mosaic_name,
                     "quad_ids": sorted(set(quad_ids))}
                    for (month, mosaic_id, mosaic_name), quad_ids in sorted(grouped.items())]
        batch = _batch(products)
        batches.append(batch)
        for row in chunk:
            assignments[source_key(row)] = (index, batch["batch_id"])
    return batches, assignments


def _full_index(plan: dict) -> dict[str, dict]:
    rows = []
    for original in plan["products"]:
        row = {**original, "series_id": original.get("series_id") or plan["series_id"]}
        row["month"] = row.get("month") or row.get("period_start", "")[:7]
        rows.append(row)
    index = {source_key(row): row for row in rows}
    if len(index) != len(rows):
        raise ValueError("Full plan contains duplicate source units")
    return index


def load_qualified(args: argparse.Namespace, full: dict) -> list[dict]:
    index = _full_index(full)
    stage = json.loads(args.p5a_stage_report.read_text(encoding="utf-8"))
    if (stage.get("expected"), stage.get("passed"), stage.get("blocked"),
            stage.get("failed"), stage.get("pending")) != (64, 64, 0, 0, 0):
        raise ValueError("P5a stage is not 64/64 passed")
    if stage.get("promotion_eligible") is not False or \
            "historical_online_budget_unknown" not in stage.get("promotion_blockers", []):
        raise ValueError("P5a historical budget limitation is not preserved")

    qualified: list[dict] = []
    for status in stage["rows"]:
        if status.get("state") != "passed":
            raise ValueError("P5a contains a non-passed source")
        provenance_path = args.p5a_provenance / f"{status['representation_id']}.json"
        provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
        product = {**provenance["product"]}
        key = source_key(product)
        if key not in index or any(str(product[field]) != str(index[key][field])
                                   for field in ("series_id", "mosaic_id", "quad_id", "month")):
            raise ValueError(f"P5a source absent from full plan: {key}")
        store = Path(provenance["store_path"])
        archive_location = store if store.is_absolute() else args.p5a_archive / store
        if not archive_location.exists():
            raise FileNotFoundError(archive_location)
        qualified.append({**index[key], "source_key": key,
                          "disposition": "reused_qualified_p5a",
                          "qualification_evidence": str(args.p5a_stage_report),
                          "source_sha256": provenance["source_sha256"],
                          "source_bytes": int(provenance["source_bytes"]),
                          "representation_id": status["representation_id"],
                          "archive_location": str(archive_location),
                          "source_location": provenance.get("source_path", ""),
                          "stratum": era_for(product["month"]),
                          "planned_batch_index": "", "planned_batch_id": ""})

    decision = json.loads(args.confirm_decision.read_text(encoding="utf-8"))
    if decision.get("status") != "complete" or decision.get("eligible_for_next_stage") is not True:
        raise ValueError("48-source confirmation set is not eligible")
    manifest = json.loads(args.confirm_manifest.read_text(encoding="utf-8"))
    if len(manifest) != 48:
        raise ValueError(f"Expected 48 confirmation sources, found {len(manifest)}")
    for item in manifest:
        product = {**item, "series_id": full["series_id"]}
        key = source_key(product)
        if key not in index:
            raise ValueError(f"Confirmation source absent from full plan: {key}")
        archive_location = (args.confirm_root / "candidates" / "b0_original_jpeg_chunks" /
                            f"{item['quad_id']}.zarr")
        if not archive_location.exists() or not Path(item["path"]).exists():
            raise FileNotFoundError(f"Missing confirmation source or representation for {key}")
        qualified.append({**index[key], "source_key": key,
                          "disposition": "reused_qualified_confirm48",
                          "qualification_evidence": str(args.confirm_decision),
                          "source_sha256": item["source_sha256"],
                          "source_bytes": int(item["source_bytes"]),
                          "representation_id": "b0_original_jpeg_chunks",
                          "archive_location": str(archive_location),
                          "source_location": item["path"],
                          "stratum": era_for(item["month"]),
                          "planned_batch_index": "", "planned_batch_id": ""})

    keys = [row["source_key"] for row in qualified]
    if len(keys) != len(set(keys)):
        duplicates = [key for key, count in Counter(keys).items() if count > 1]
        raise ValueError(f"Qualified source sets overlap: {duplicates[:3]}")
    return qualified


def source_snapshot(repo: Path) -> dict:
    paths = sorted((repo / "src" / "psgrits").glob("*.py"))
    paths += [repo / "pyproject.toml", Path(__file__).resolve()]
    files = [{"path": str(path.relative_to(repo)) if path.is_relative_to(repo) else str(path),
              "sha256": sha256_file(path)} for path in paths]
    try:
        head = subprocess.check_output(
            ["git", "-c", f"safe.directory={repo.as_posix()}", "rev-parse", "HEAD"],
            cwd=repo, text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        head = None
    return {"git_head_baseline": head,
            "aggregate_sha256": hashlib.sha256(canonical_bytes(files)).hexdigest(),
            "files": files}


def package_versions() -> dict[str, str | None]:
    versions = {}
    for name in ("psgrits", "numpy", "rasterio", "zarr", "tifffile", "imagecodecs", "google-crc32c"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def write_csv(path: Path, rows: list[dict]) -> str:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SOURCE_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return sha256_file(path)


def main(args: argparse.Namespace) -> int:
    if args.target < 1 or args.batch_size < 1 or args.max_asset_mib < 1:
        raise ValueError("Target, batch size and asset limit must be positive")
    full = json.loads(args.full_plan.read_text(encoding="utf-8"))
    qualified = load_qualified(args, full)
    n0 = len(qualified)
    new_count = max(0, args.target - n0)
    full_index = _full_index(full)
    eligible = [row for key, row in full_index.items()
                if key not in {item["source_key"] for item in qualified}]
    by_era = {name: [row for row in eligible if start <= row["month"] <= end]
              for name, start, end in ERAS}
    quotas = largest_remainder_quotas({name: len(rows) for name, rows in by_era.items()}, new_count)
    selected = []
    for name, _, _ in ERAS:
        selected.extend({**row, "stratum": name} for row in diverse(by_era[name], quotas[name]))
    selected.sort(key=lambda row: (row["stratum"], hashlib.sha256(source_key(row).encode()).hexdigest()))
    if len({source_key(row) for row in selected}) != new_count:
        raise RuntimeError("New selection is not unique")
    batches, assignments = build_batches(selected, args.batch_size)
    for row in selected:
        batch_index, batch_id = assignments[source_key(row)]
        row.update({"source_key": source_key(row), "disposition": "planned_new_unreceived",
                    "qualification_evidence": "", "source_sha256": "", "source_bytes": "",
                    "representation_id": "", "archive_location": "", "source_location": "",
                    "planned_batch_index": batch_index, "planned_batch_id": batch_id})

    args.output.mkdir(parents=True, exist_ok=True)
    inventory = sorted(qualified, key=lambda row: row["source_key"]) + selected
    inventory_path = args.output / "source_inventory.csv"
    inventory_sha = write_csv(inventory_path, inventory)

    hard_budget = new_count * args.max_asset_mib * 2**20
    known_sizes = sorted(int(row["source_bytes"]) for row in qualified)
    size_median = int(median(known_sizes))
    size_p95 = known_sizes[math.ceil(0.95 * len(known_sizes)) - 1]
    plan = {"schema_version": 1, "series_id": full["series_id"], "extent_kind": "full_quad",
            "products": [{key: row[key] for key in ("series_id", "mosaic_id", "mosaic_name", "month",
                                                     "quad_id", "quad_bbox", "percent_covered")}
                         for row in selected],
            "memberships": [row for row in full.get("memberships", [])
                            if source_key({**row, "series_id": full["series_id"]}) in assignments],
            "batches": batches, "already_archived_quad_months": 0,
            "canary": {"stage_id": args.stage_id, "state": "frozen_pending_execution_approval",
                       "source_count": new_count, "cumulative_start": n0,
                       "cumulative_target": args.target, "per_asset_limit_mib": args.max_asset_mib,
                       "hard_source_byte_upper_bound": hard_budget,
                       "budget_scope": "new received source bytes including failed, interrupted and retried attempts",
                       "plan_sha256_scope": "canonical JSON with canary.plan_sha256 omitted"}}
    identity = hashlib.sha256(canonical_bytes(plan)).hexdigest()
    plan["canary"]["plan_sha256"] = identity
    quad_plan_path = args.output / "p5b_quad_plan.json"
    quad_plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    load_plan(quad_plan_path)

    repo = Path(__file__).resolve().parents[4]
    environment = {"schema_version": 1, "frozen_at": args.frozen_at,
                   "python": sys.version, "platform": platform.platform(),
                   "packages": package_versions(), "source_snapshot": source_snapshot(repo)}
    environment_path = args.output / "environment.json"
    environment_path.write_text(json.dumps(environment, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8")

    frozen_config = json.loads(args.frozen_config.read_text(encoding="utf-8"))
    evidence = {str(path): sha256_file(path) for path in (
        args.full_plan, args.p5a_stage_report, args.p5a_supplemental_report,
        args.confirm_manifest, args.confirm_decision, args.frozen_config)}
    batch_plan = {
        "schema_version": 1, "stage_id": args.stage_id,
        "state": "frozen_pending_execution_approval", "frozen_at": args.frozen_at,
        "scope": {"series_id": full["series_id"], "source_unit": "series_id|mosaic_id|quad_id|month",
                  "catalog_source_count": len(full_index), "qualified_reused_n0": n0,
                  "new_source_count": new_count, "cumulative_target": args.target,
                  "qualified_total_if_all_new_pass": n0 + new_count,
                  "existing_qualification_counts": dict(Counter(row["disposition"] for row in qualified)),
                  "new_source_era_quotas": quotas, "local_batch_size": args.batch_size,
                  "local_batch_count": len(batches), "cloud_filter": "none"},
        "resources": {"hard_new_receive_budget_bytes": hard_budget,
                      "hard_new_receive_budget_gib": hard_budget / 2**30,
                      "known_qualified_source_count_for_estimate": len(known_sizes),
                      "known_source_size_median_bytes": size_median,
                      "known_source_size_p95_bytes": size_p95,
                      "estimated_new_success_bytes_at_median": new_count * size_median,
                      "estimated_new_success_bytes_at_p95": new_count * size_p95,
                      "max_asset_mib": args.max_asset_mib, "workers": 1,
                      "min_free_gib": args.min_free_gib,
                      "budget_includes_failed_interrupted_retried_bytes": True},
        "storage": {"output_root": str(args.output_root),
                    "budget_ledger": str(args.output_root / "resource_budget.sqlite"),
                    "stage_report_root": str(args.output_root / "qa")},
        "frozen_b0_config": {"path": str(args.frozen_config),
                             "file_sha256": evidence[str(args.frozen_config)],
                             "config_sha256": frozen_config["config_sha256"],
                             "layout": frozen_config["layout"],
                             "process_index_cache_bytes": frozen_config["process_index_cache_bytes"]},
        "identities": {"quad_plan_identity_sha256": identity,
                       "quad_plan_file_sha256": sha256_file(quad_plan_path),
                       "source_inventory_sha256": inventory_sha,
                       "environment_sha256": sha256_file(environment_path),
                       "source_snapshot_sha256": environment["source_snapshot"]["aggregate_sha256"]},
        "evidence_files": evidence,
        "history_disposition": {"decision_id": args.history_decision_id, "status": "accepted",
                                "does_not_retroactively_approve_p5a_budget": True},
        "execution_approval": {"status": "pending", "approved_plan_sha256": None,
                               "approved_receive_budget_bytes": 0,
                               "note": "Freezing this plan does not authorize Planet requests."},
        "first_batch": {"index": 1 if batches else None,
                        "batch_id": batches[0]["batch_id"] if batches else None,
                        "source_count": batches[0]["quad_months"] if batches else 0,
                        "hard_reservation_bytes": (batches[0]["quad_months"] if batches else 0)
                                                  * args.max_asset_mib * 2**20},
        "execution_command": [str(args.executable), "quad-fetch", "--plan", str(quad_plan_path),
                              "--output", str(args.output_root), "--max-batches", "1",
                              "--workers", "1", "--max-asset-mib", str(args.max_asset_mib),
                              "--format", "zarr", "--zarr-layout", "b0", "--min-free-gib",
                              str(args.min_free_gib), "--execute"],
    }
    batch_plan_path = args.output / "p5b_batch_plan.json"
    batch_plan_path.write_text(json.dumps(batch_plan, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
    print(json.dumps({"state": batch_plan["state"], "n0": n0, "new_sources": new_count,
                      "target": args.target, "batches": len(batches),
                      "hard_budget_bytes": hard_budget,
                      "hard_budget_gib": hard_budget / 2**30,
                      "plan_identity_sha256": identity,
                      "output": str(args.output)}, indent=2))
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--full-plan", type=Path, required=True)
    result.add_argument("--p5a-stage-report", type=Path, required=True)
    result.add_argument("--p5a-supplemental-report", type=Path, required=True)
    result.add_argument("--p5a-provenance", type=Path, required=True)
    result.add_argument("--p5a-archive", type=Path, required=True)
    result.add_argument("--confirm-manifest", type=Path, required=True)
    result.add_argument("--confirm-decision", type=Path, required=True)
    result.add_argument("--confirm-root", type=Path, required=True)
    result.add_argument("--frozen-config", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--output-root", type=Path, required=True)
    result.add_argument("--executable", type=Path, required=True)
    result.add_argument("--stage-id", default="P5B-1000-20260920-01")
    result.add_argument("--history-decision-id", default="P5A-HISTORICAL-BUDGET-20260920-01")
    result.add_argument("--frozen-at", required=True)
    result.add_argument("--target", type=int, default=1000)
    result.add_argument("--batch-size", type=int, default=32)
    result.add_argument("--max-asset-mib", type=int, default=64)
    result.add_argument("--min-free-gib", type=int, default=100)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
