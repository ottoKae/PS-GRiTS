"""Resume the frozen P5b CLI after a bounded set of transient source failures."""

from __future__ import annotations

import argparse
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path


RETRYABLE_REASONS = {"FileNotFoundError", "RemoteDisconnected", "TimeoutError"}
RETRYABLE_PREBUDGET_TEXT = ("RemoteDisconnected", "timed out", "connection failed")


def run_visible(command: list[str]) -> tuple[int, str]:
    """Stream merged output while retaining a small tail for failure classification."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, encoding="utf-8", errors="replace", bufsize=1)
    tail: list[str] = []
    assert process.stdout is not None
    for line in process.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        tail.append(line)
        if len(tail) > 20:
            tail.pop(0)
    return process.wait(), "".join(tail)


def attempt_id(ledger: Path) -> int:
    if not ledger.exists():
        return 0
    with sqlite3.connect(ledger) as db:
        return int(db.execute("SELECT COALESCE(MAX(id),0) FROM budget_attempts").fetchone()[0])


def failures_after(ledger: Path, after_id: int) -> list[tuple[str, str]]:
    with sqlite3.connect(ledger) as db:
        return [(str(row[0]), str(row[1])) for row in db.execute(
            "SELECT source_key,reason FROM budget_attempts WHERE id>? AND state='failed' ORDER BY id",
            (after_id,))]


def all_failure_counts(ledger: Path) -> Counter:
    with sqlite3.connect(ledger) as db:
        return Counter(str(row[0]) for row in db.execute(
            "SELECT source_key FROM budget_attempts WHERE state='failed'"))


def main(args: argparse.Namespace) -> int:
    ledger = args.output / "resource_budget.sqlite"
    command = [str(args.executable), "quad-fetch", "--plan", str(args.plan),
               "--output", str(args.output), "--max-batches", str(args.max_batches),
               "--workers", "1", "--max-asset-mib", "64", "--format", "zarr",
               "--zarr-layout", "b0", "--min-free-gib", "100", "--execute"]
    for restart in range(args.max_restarts + 1):
        before = attempt_id(ledger)
        returncode, output_tail = run_visible(command)
        if returncode == 0:
            print(f"P5b completed after {restart} bounded restart(s).", flush=True)
            return 0
        failures = failures_after(ledger, before)
        if not failures:
            if any(marker in output_tail for marker in RETRYABLE_PREBUDGET_TEXT) and \
                    restart < args.max_restarts:
                print(f"Retrying after a transient pre-budget connection failure; restart "
                      f"{restart + 1}/{args.max_restarts}", flush=True)
                time.sleep(args.retry_delay_seconds)
                continue
            raise RuntimeError(f"P5b exited {returncode} without a retryable failed budget attempt")
        unexpected = [(key, reason) for key, reason in failures if reason not in RETRYABLE_REASONS]
        counts = all_failure_counts(ledger)
        exhausted = [(key, counts[key]) for key, _ in failures if counts[key] > args.max_source_failures]
        if unexpected or exhausted or restart == args.max_restarts:
            raise RuntimeError(f"P5b retry gate stopped: unexpected={unexpected}, exhausted={exhausted}, "
                               f"restart={restart}/{args.max_restarts}")
        print(f"Retrying after transient failures: {failures}; restart {restart + 1}/"
              f"{args.max_restarts}", flush=True)
        time.sleep(args.retry_delay_seconds)
    return 1


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--executable", type=Path, required=True)
    result.add_argument("--plan", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    result.add_argument("--max-batches", type=int, default=28)
    result.add_argument("--max-restarts", type=int, default=20)
    result.add_argument("--max-source-failures", type=int, default=3)
    result.add_argument("--retry-delay-seconds", type=float, default=5.0)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
