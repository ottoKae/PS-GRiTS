"""Freeze-manifest status and promotion report for bounded canaries."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .b0_archive import active_representations


STATES = ("passed", "blocked", "failed", "pending")


def stage_report(*, root: Path, plan: dict, report: Path) -> dict:
    products = plan.get("products", [])
    verified_path = root / "qa" / "pixel_integrity.json"
    verified = {}
    if verified_path.exists():
        payload = json.loads(verified_path.read_text(encoding="utf-8"))
        verified = {(row.get("mosaic_id"), row.get("quad_id"), row.get("month"),
                     row.get("series_id")): row for row in payload.get("records", [])}
    active = {(row["mosaic_id"], row["quad_id"], row["month"], row["series_id"]): row
              for row in active_representations(root)}
    budget = {}
    budget_path = root / "resource_budget.sqlite"
    if budget_path.exists():
        import sqlite3
        with sqlite3.connect(budget_path) as db:
            for row in db.execute("""SELECT source_key,state,reason FROM budget_attempts
                                     ORDER BY id"""):
                budget[row[0]] = (row[1], row[2])
    supplemental_path = root / "qa" / "p5a_supplemental_report.json"
    supplemental = json.loads(supplemental_path.read_text(encoding="utf-8")) if supplemental_path.exists() else {}
    rows = []
    for product in products:
        key = (product["mosaic_id"], product["quad_id"], product["month"], plan["series_id"])
        source_key = "|".join(str(product.get(k, plan["series_id"]))
                                for k in ("series_id", "mosaic_id", "quad_id", "month"))
        receipt_path = root / "direct" / product["mosaic_id"] / product["quad_id"] / "receipt.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.exists() else {}
        verification = verified.get(key, {})
        active_row = active.get(key)
        if verification.get("status") == "corrupt":
            state, reason = "failed", "quad_verify_corrupt"
        elif (receipt.get("state") == "complete" and verification.get("status") == "verified"
              and active_row is not None and active_row.get("representation_id") == receipt.get("representation_id")):
            state, reason = "passed", "complete_and_verified"
        elif source_key in budget and budget[source_key][0] in {"blocked", "failed"}:
            state, reason = budget[source_key]
        else:
            state, reason = "pending", "missing_complete_verification"
        rows.append({"series_id": plan["series_id"], "mosaic_id": product["mosaic_id"],
                     "quad_id": product["quad_id"], "month": product["month"],
                     "state": state, "reason": reason,
                     "representation_id": (active_row or {}).get("representation_id", ""),
                     "receipt_status": receipt.get("status", ""),
                     "verify_status": verification.get("status", "")})
    counts = {state: sum(row["state"] == state for row in rows) for state in STATES}
    blockers = []
    if len(products) != 64 or counts != {"passed": 64, "blocked": 0, "failed": 0, "pending": 0}:
        blockers.append("source_states")
    if not supplemental.get("local_contracts_passed"):
        blockers.append("local_contracts")
    if not supplemental.get("historical_online_budget_known"):
        blockers.append("historical_online_budget_unknown")
    result = {"schema_version": 1, "expected": len(products), **counts,
              "promotion_eligible": not blockers, "promotion_blockers": blockers,
              "rows": rows}
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (report.parent / "canary_sources.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]) if rows else
                                ("series_id", "mosaic_id", "quad_id", "month", "state", "reason",
                                 "representation_id", "receipt_status", "verify_status"))
        writer.writeheader()
        writer.writerows(rows)
    return result
