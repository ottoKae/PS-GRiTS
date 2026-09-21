"""Audit a completed prefix of the frozen P5b direct-Quad plan."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from psgrits.b0_archive import active_representations
from psgrits.resource_guard import TransferBudget
from psgrits.quads import load_plan


def source_key(row: dict) -> str:
    return "|".join(str(row[key]) for key in ("series_id", "mosaic_id", "quad_id", "month"))


def main(args: argparse.Namespace) -> int:
    plan = load_plan(args.plan)
    selected = {(item["mosaic_id"], quad_id)
                for batch in plan["batches"][:args.max_batches]
                for item in batch["products"] for quad_id in item["quad_ids"]}
    products = {(row["mosaic_id"], row["quad_id"]): row for row in plan["products"]}
    expected = {source_key(products[key]) for key in selected}
    active = {source_key(row): row for row in active_representations(args.output)}
    verify = json.loads(args.verify_report.read_text(encoding="utf-8"))
    verified = {source_key(row) for row in verify["records"] if row["status"] == "verified"}
    budget = TransferBudget.from_plan(args.output, plan)
    if budget is None:
        raise RuntimeError("Frozen plan has no persistent receive budget")
    budget_report = budget.report()
    committed_attempts = {row["source_key"] for row in budget_report["attempts"]
                          if row["state"] == "committed"}
    failed_attempts = [row for row in budget_report["attempts"] if row["state"] == "failed"]
    blocking_attempts = [row for row in budget_report["attempts"]
                         if row["state"] in {"active", "blocked"}]
    unresolved_failed = [row for row in failed_attempts if row["source_key"] not in committed_attempts]
    receipts = {}
    receipt_errors = []
    for key in expected:
        _, mosaic_id, quad_id, _ = key.split("|")
        path = args.output / "direct" / mosaic_id / quad_id / "receipt.json"
        if not path.exists():
            receipt_errors.append(f"missing receipt: {key}")
            continue
        receipt = json.loads(path.read_text(encoding="utf-8"))
        receipts[key] = receipt
        if receipt.get("state") != "complete" or receipt.get("archive_format") != "b0":
            receipt_errors.append(f"invalid receipt: {key}")
    residues = [str(path) for path in args.output.rglob("*")
                if path.name.endswith((".part", ".tmp"))]
    residues.extend(str(path) for path in args.output.rglob("staging")
                    if path.is_dir() and any(path.iterdir()))
    errors = []
    for label, actual in (("active", set(active)), ("verified", verified),
                          ("committed_budget_attempts", committed_attempts),
                          ("receipts", set(receipts))):
        if actual != expected:
            errors.append({"check": label, "missing": sorted(expected - actual),
                           "unexpected": sorted(actual - expected)})
    if verify.get("corrupt") or verify.get("verified") != len(expected):
        errors.append({"check": "verify_summary", "report": verify})
    if blocking_attempts or unresolved_failed:
        errors.append({"check": "budget_attempt_states", "blocking": blocking_attempts,
                       "unresolved_failed": unresolved_failed})
    if receipt_errors:
        errors.append({"check": "receipts", "messages": receipt_errors})
    if residues:
        errors.append({"check": "temporary_residues", "paths": residues})
    free_bytes = shutil.disk_usage(args.output).free
    if free_bytes < args.min_free_gib * 2**30:
        errors.append({"check": "disk_reserve", "free_bytes": free_bytes})
    report = {
        "schema_version": 1, "stage_id": plan["canary"]["stage_id"],
        "plan_identity_sha256": plan["canary"]["plan_sha256"],
        "status": "passed" if not errors else "failed", "max_batches": args.max_batches,
        "expected_new_sources": len(expected), "active_sources": len(active),
        "verified_sources": len(verified), "complete_receipts": len(receipts),
        "committed_budget_attempts": len(committed_attempts),
        "historical_failed_attempts": len(failed_attempts),
        "historical_failed_received_bytes": sum(int(row["received_bytes"])
                                                 for row in failed_attempts),
        "blocking_attempts": len(blocking_attempts),
        "unresolved_failed_sources": len(unresolved_failed),
        "qualified_reused_n0": args.qualified_reused_n0,
        "cumulative_qualified_sources": args.qualified_reused_n0 + len(verified),
        "budget_bytes": budget_report["budget_bytes"],
        "received_or_reserved_bytes": budget_report["used_or_reserved_bytes"],
        "remaining_budget_bytes": budget_report["remaining_bytes"],
        "free_bytes": free_bytes, "temporary_residues": len(residues), "errors": errors,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--plan", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--verify-report", type=Path, required=True)
    result.add_argument("--report", type=Path, required=True)
    result.add_argument("--max-batches", type=int, required=True)
    result.add_argument("--qualified-reused-n0", type=int, default=112)
    result.add_argument("--min-free-gib", type=int, default=100)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
