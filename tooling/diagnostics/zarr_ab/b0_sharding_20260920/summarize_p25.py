"""Summarize the bounded index-cache P2.5 comparison."""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from pathlib import Path

import numpy as np


def percentile(values, q):
    return float(np.percentile(np.asarray(values, dtype=float), q))


def main(args: argparse.Namespace) -> int:
    reports = {}
    for candidate in ("b0", "smonth"):
        paths = sorted(args.root.glob(f"{candidate}_cache_fused_r*.json"))
        if len(paths) != 5:
            raise RuntimeError(f"Expected five {candidate} reports, found {len(paths)}")
        reports[candidate] = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    rows = []
    for task in reports["b0"][0]["raw_seconds"]:
        base = [value for report in reports["b0"] for value in report["raw_seconds"][task]]
        test = [value for report in reports["smonth"] for value in report["raw_seconds"][task]]
        row = {"task": task, "b0_n": len(base), "smonth_n": len(test),
               "b0_p50_seconds": statistics.median(base), "b0_p95_seconds": percentile(base, 95),
               "smonth_p50_seconds": statistics.median(test),
               "smonth_p95_seconds": percentile(test, 95)}
        row["p50_vs_b0"] = row["smonth_p50_seconds"] / row["b0_p50_seconds"]
        row["p95_vs_b0"] = row["smonth_p95_seconds"] / row["b0_p95_seconds"]
        row["p50_gate_pass"] = row["p50_vs_b0"] <= 1.25
        row["p95_gate_pass"] = row["p95_vs_b0"] <= 1.50
        rows.append(row)
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "read_summary.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    sample = reports["smonth"][0]
    decision = {"state": args.state, "candidate": "smonth", "reader": sample["reader"],
                "pipeline": sample["pipeline"], "rounds": 5,
                "index_cache_bytes": 64 << 20, "max_gap_bytes": 1 << 20,
                "read_gate_pass": all(row["p50_gate_pass"] and row["p95_gate_pass"] for row in rows),
                "task_ratios": {row["task"]: {"p50_vs_b0": row["p50_vs_b0"],
                                                "p95_vs_b0": row["p95_vs_b0"]}
                                for row in rows},
                "smonth_physical_io_per_round": sample["data_io"],
                "smonth_index_cache_per_round": sample["index_cache"],
                "series_workloads": sample.get("series_workloads", {})}
    (args.output / "decision.json").write_text(json.dumps(decision, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(decision, indent=2))
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--root", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--state", default="p2_5_complete")
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
