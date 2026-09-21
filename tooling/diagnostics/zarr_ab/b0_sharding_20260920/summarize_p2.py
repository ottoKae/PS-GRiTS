"""Summarize the frozen five-round B0 sharding comparison."""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path

import numpy as np


DATA_OBJECTS = {"b0": 10_972_288, "s1024": 2_743_072,
                "s2048": 685_768, "smonth": 206_608}
NON_DATA_OBJECTS = 85_673


def main(args: argparse.Namespace) -> int:
    reports = [json.loads(path.read_text(encoding="utf-8"))
               for path in sorted((args.root / "benchmarks").glob("*_fused_r*.json"))]
    grouped = defaultdict(list)
    for report in reports:
        grouped[report["candidate"]].append(report)
    if set(grouped) != set(DATA_OBJECTS) or any(len(rows) != 5 for rows in grouped.values()):
        raise RuntimeError("Expected five Fused rounds for all four candidates")
    rows = []
    baseline = grouped["b0"]
    for candidate, candidate_reports in sorted(grouped.items()):
        for task in baseline[0]["raw_seconds"]:
            values = [value for report in candidate_reports for value in report["raw_seconds"][task]]
            base = [value for report in baseline for value in report["raw_seconds"][task]]
            p50, p95 = statistics.median(values), float(np.percentile(values, 95))
            b50, b95 = statistics.median(base), float(np.percentile(base, 95))
            rows.append({"candidate": candidate, "task": task, "n": len(values),
                         "p50_seconds": p50, "p95_seconds": p95,
                         "p50_vs_b0": p50 / b50, "p95_vs_b0": p95 / b95,
                         "p50_gate_pass": p50 / b50 <= 1.25,
                         "p95_gate_pass": p95 / b95 <= 1.50})
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "read_summary.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    storage = []
    b0_bytes = json.loads((args.root / "summaries" / "b0.json").read_text())["bytes"]
    for candidate in DATA_OBJECTS:
        observed = json.loads((args.root / "summaries" / f"{candidate}.json").read_text())
        storage.append({"candidate": candidate, "pilot_bytes": observed["bytes"],
                        "pilot_bytes_vs_b0": observed["bytes"] / b0_bytes,
                        "pilot_files": observed["files"], "projected_data_objects": DATA_OBJECTS[candidate],
                        "projected_total_persistent_objects": DATA_OBJECTS[candidate] + NON_DATA_OBJECTS,
                        "under_500k_target": DATA_OBJECTS[candidate] + NON_DATA_OBJECTS < 500_000})
    with (args.output / "storage_summary.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(storage[0]))
        writer.writeheader()
        writer.writerows(storage)

    smonth = [row for row in rows if row["candidate"] == "smonth"]
    decision = {"state": "p2_reference_complete", "rounds": 5,
                "reader": "ReferenceReader", "pipeline": "FusedCodecPipeline",
                "smonth_pixel_integrity": True,
                "smonth_storage_ratio_vs_b0": next(row["pilot_bytes_vs_b0"] for row in storage
                                                     if row["candidate"] == "smonth"),
                "smonth_projected_total_persistent_objects": 292_281,
                "smonth_read_gate_pass": all(row["p50_gate_pass"] and row["p95_gate_pass"] for row in smonth),
                "smonth_task_ratios": {row["task"]: {"p50_vs_b0": row["p50_vs_b0"],
                                                       "p95_vs_b0": row["p95_vs_b0"]}
                                         for row in smonth},
                "p2_5_required": not all(row["p50_gate_pass"] and row["p95_gate_pass"] for row in smonth),
                "note": (("Standard ReferenceReader met the frozen gate; BatchReader and index cache are not "
                          "required unless the 40-source confirmation or real consumer profile regresses.")
                         if all(row["p50_gate_pass"] and row["p95_gate_pass"] for row in smonth)
                         else "Smonth missed at least one frozen ReferenceReader gate; run bounded P2.5 diagnostics.")}
    (args.output / "decision.json").write_text(json.dumps(decision, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(decision, indent=2))
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--root", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
