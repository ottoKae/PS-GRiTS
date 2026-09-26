"""Small durable guards for bounded direct-Quad transfers."""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class BudgetExceeded(RuntimeError):
    """The persistent source-byte budget cannot accept another attempt."""


def ensure_free_space(root: Path, *, reserve_gib: int, additional_bytes: int = 0) -> None:
    anchor = root if root.exists() else root.parent
    while not anchor.exists() and anchor != anchor.parent:
        anchor = anchor.parent
    usage = shutil.disk_usage(anchor)
    required = reserve_gib * 2**30 + max(0, additional_bytes)
    if usage.free < required:
        raise OSError(f"Insufficient disk space: need {required} bytes including {reserve_gib} GiB reserve, "
                      f"have {usage.free}")


class TransferBudget:
    """Persist reservations and received bytes across retries and process runs."""

    def __init__(self, root: Path, *, canary_id: str, budget_bytes: int):
        if budget_bytes < 1:
            raise ValueError("budget_bytes must be positive")
        self.root = root
        self.path = root / "resource_budget.sqlite"
        self.canary_id = canary_id
        self.budget_bytes = budget_bytes
        root.mkdir(parents=True, exist_ok=True)
        self._init()

    @classmethod
    def from_plan(cls, root: Path, plan: dict) -> "TransferBudget | None":
        canary = plan.get("canary") or {}
        budget = canary.get("hard_source_byte_upper_bound")
        if not budget:
            return None
        return cls(root, canary_id=str(canary.get("plan_sha256") or "unhashed-plan"),
                   budget_bytes=int(budget))

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA busy_timeout=30000")
        return db

    @contextmanager
    def _session(self):
        db = self._connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _init(self) -> None:
        with self._session() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS budget_meta (
                canary_id TEXT PRIMARY KEY, budget_bytes INTEGER NOT NULL,
                created_at REAL NOT NULL)""")
            row = db.execute("SELECT budget_bytes FROM budget_meta WHERE canary_id=?",
                             (self.canary_id,)).fetchone()
            if row and int(row[0]) != self.budget_bytes:
                raise ValueError("Existing resource budget differs from the frozen canary budget")
            if not row:
                db.execute("INSERT INTO budget_meta VALUES (?,?,?)",
                           (self.canary_id, self.budget_bytes, time.time()))
            db.execute("""CREATE TABLE IF NOT EXISTS budget_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, canary_id TEXT NOT NULL, source_key TEXT NOT NULL,
                state TEXT NOT NULL, reserved_bytes INTEGER NOT NULL,
                received_bytes INTEGER NOT NULL DEFAULT 0,
                released_bytes INTEGER NOT NULL DEFAULT 0,
                reason TEXT, started_at REAL NOT NULL, finished_at REAL)""")
            columns = {column[1] for column in db.execute("PRAGMA table_info(budget_attempts)")}
            if "canary_id" not in columns:
                db.execute("ALTER TABLE budget_attempts ADD COLUMN canary_id TEXT")
                identities = [item[0] for item in db.execute("SELECT canary_id FROM budget_meta")]
                inherited = identities[0] if len(identities) == 1 else "legacy_unassigned"
                db.execute("UPDATE budget_attempts SET canary_id=? WHERE canary_id IS NULL", (inherited,))

    def _usage(self, db: sqlite3.Connection) -> int:
        row = db.execute("""SELECT COALESCE(SUM(received_bytes +
            CASE WHEN state='active' THEN MAX(reserved_bytes-received_bytes,0) ELSE 0 END),0)
            FROM budget_attempts WHERE canary_id=?""", (self.canary_id,)).fetchone()
        return int(row[0] or 0)

    def used_bytes(self) -> int:
        with self._session() as db:
            return self._usage(db)

    def remaining_bytes(self) -> int:
        with self._session() as db:
            return max(0, self.budget_bytes - self._usage(db))

    def recover_source(self, source_key: str) -> None:
        """Settle abandoned attempts while the caller exclusively locks this source.

        A killed process may have received bytes not yet logged. Charge the full
        reservation; never release uncertain consumption back into the budget.
        """
        with self._session() as db:
            db.execute("""UPDATE budget_attempts SET state='failed', received_bytes=reserved_bytes,
                          released_bytes=0, reason='interrupted_reserved_bytes_charged', finished_at=?
                          WHERE canary_id=? AND source_key=? AND state='active'""",
                       (time.time(), self.canary_id, source_key))

    def reserve_up_to(self, source_key: str, maximum_bytes: int) -> tuple[int, int]:
        """Reserve no more than the remaining durable budget for an unknown-size body."""
        if maximum_bytes < 1:
            raise ValueError("maximum_bytes must be positive")
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            remaining = max(0, self.budget_bytes - self._usage(db))
            allowance = min(maximum_bytes, remaining)
            if allowance < 1:
                now = time.time()
                db.execute("""INSERT INTO budget_attempts
                    (canary_id,source_key,state,reserved_bytes,reason,started_at,finished_at)
                    VALUES (?,?,?,?,?,?,?)""", (self.canary_id, source_key, "blocked", 0,
                    "source_budget_exhausted", now, now))
                db.commit()
                raise BudgetExceeded("Source budget exhausted")
            cur = db.execute("""INSERT INTO budget_attempts
                (canary_id,source_key,state,reserved_bytes,started_at) VALUES (?,?,?,?,?)""",
                             (self.canary_id, source_key, "active", allowance, time.time()))
            return int(cur.lastrowid), allowance

    def reserve(self, source_key: str, requested_bytes: int) -> int:
        if requested_bytes < 1:
            raise ValueError("requested_bytes must be positive")
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            used = self._usage(db)
            if used + requested_bytes > self.budget_bytes:
                db.execute("""INSERT INTO budget_attempts
                    (canary_id,source_key,state,reserved_bytes,reason,started_at,finished_at)
                    VALUES (?,?,?,?,?,?,?)""", (self.canary_id, source_key, "blocked", 0,
                    "source_budget_exhausted", time.time(), time.time()))
                db.commit()
                raise BudgetExceeded(f"Source budget exhausted: {used}+{requested_bytes}>{self.budget_bytes}")
            cur = db.execute("""INSERT INTO budget_attempts
                (canary_id,source_key,state,reserved_bytes,started_at) VALUES (?,?,?,?,?)""",
                             (self.canary_id, source_key, "active", requested_bytes, time.time()))
            return int(cur.lastrowid)

    def block(self, source_key: str, reason: str) -> None:
        with self._session() as db:
            now = time.time()
            db.execute("""INSERT INTO budget_attempts
                (canary_id,source_key,state,reserved_bytes,reason,started_at,finished_at)
                VALUES (?,?,?,?,?,?,?)""", (self.canary_id, source_key, "blocked", 0, reason, now, now))

    def record(self, attempt_id: int, received_bytes: int) -> None:
        with self._session() as db:
            row = db.execute("""SELECT reserved_bytes,received_bytes FROM budget_attempts
                              WHERE id=? AND canary_id=?""", (attempt_id, self.canary_id)).fetchone()
            if not row or received_bytes < 0 or received_bytes > int(row[0]):
                raise RuntimeError("Invalid resource-budget byte update")
            db.execute("UPDATE budget_attempts SET received_bytes=? WHERE id=?",
                       (received_bytes, attempt_id))

    def finish(self, attempt_id: int, *, state: str, reason: str | None = None) -> None:
        if state not in {"committed", "failed", "blocked"}:
            raise ValueError(f"Invalid budget terminal state: {state}")
        with self._session() as db:
            row = db.execute("""SELECT reserved_bytes,received_bytes FROM budget_attempts
                              WHERE id=? AND canary_id=?""", (attempt_id, self.canary_id)).fetchone()
            if not row:
                raise KeyError(attempt_id)
            released = max(0, int(row[0]) - int(row[1]))
            db.execute("""UPDATE budget_attempts SET state=?, released_bytes=?, reason=?, finished_at=?
                         WHERE id=?""", (state, released, reason, time.time(), attempt_id))

    def report(self) -> dict:
        with self._session() as db:
            rows = [dict(zip(("id", "source_key", "state", "reserved_bytes", "received_bytes",
                              "released_bytes", "reason", "started_at", "finished_at"), row))
                    for row in db.execute("""SELECT id,source_key,state,reserved_bytes,received_bytes,
                                          released_bytes,reason,started_at,finished_at
                                          FROM budget_attempts WHERE canary_id=? ORDER BY id""",
                                          (self.canary_id,))]
            used = self._usage(db)
        return {"schema_version": 2, "canary_id": self.canary_id,
                "budget_bytes": self.budget_bytes, "used_or_reserved_bytes": used,
                "remaining_bytes": max(0, self.budget_bytes - used), "attempts": rows}

    def write_report(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.report(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
