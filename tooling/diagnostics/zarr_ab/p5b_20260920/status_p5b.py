"""Print a compact read-only status from a P5b persistent budget ledger."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    with sqlite3.connect(args.ledger) as db:
        attempts = db.execute("""SELECT id,source_key,state,reserved_bytes,received_bytes,reason,
                              started_at,finished_at FROM budget_attempts ORDER BY id DESC LIMIT 5""").fetchall()
        report = {
            "attempt_count": db.execute("SELECT COUNT(*) FROM budget_attempts").fetchone()[0],
            "active_count": db.execute(
                "SELECT COUNT(*) FROM budget_attempts WHERE state='active'").fetchone()[0],
            "states": dict(db.execute(
                "SELECT state,COUNT(*) FROM budget_attempts GROUP BY state").fetchall()),
            "received_bytes": db.execute(
                "SELECT COALESCE(SUM(received_bytes),0) FROM budget_attempts").fetchone()[0],
            "committed_received_bytes": db.execute(
                "SELECT COALESCE(SUM(received_bytes),0) FROM budget_attempts WHERE state='committed'"
            ).fetchone()[0],
            "failed_received_bytes": db.execute(
                "SELECT COALESCE(SUM(received_bytes),0) FROM budget_attempts WHERE state='failed'"
            ).fetchone()[0],
            "first_started_at": db.execute(
                "SELECT MIN(started_at) FROM budget_attempts").fetchone()[0],
            "last_finished_at": db.execute(
                "SELECT MAX(finished_at) FROM budget_attempts").fetchone()[0],
            "last_attempts": attempts,
        }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
