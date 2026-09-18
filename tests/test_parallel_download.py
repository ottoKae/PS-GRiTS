import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from threading import Barrier, Lock
from unittest.mock import patch
from uuid import uuid4

from psgrits.cli import _RequestPacer, main
from test_core import AOIS


class ParallelDownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workspace = Path(__file__).resolve().parents[3]
        cls.run_dir = workspace / ".tmp" / "tests" / "psgrits" / uuid4().hex[:8]
        cls.run_dir.mkdir(parents=True)

    def run_batch(self, fail=False):
        rows = [dict(candidate_id=f"C{i}", plot_id="P001", aoi_id="P001",
                     source_kind="basemaps", source_id=f"M{i}", mosaic_name=f"month_{i}",
                     download_permission="unknown") for i in range(4)]
        rows.append(rows[0].copy())  # Same request must not race with itself.
        barrier, lock = Barrier(2), Lock()
        active = peak = 0
        clients, completed = [], []

        def deliver(client, request, root, poll, wait):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                clients.append(client)
            try:
                barrier.wait(timeout=5)
                if fail and request["products"][0]["mosaic_name"] == "month_0":
                    raise RuntimeError("simulated order failure")
                completed.append(request)
                return root / "mock-delivery"
            finally:
                with lock:
                    active -= 1

        with tempfile.TemporaryDirectory(dir=self.run_dir) as folder:
            with patch("psgrits.cli.selected_candidates", return_value=rows), \
                 patch("psgrits.cli.load_aois", return_value=AOIS), \
                 patch("psgrits.cli._client", side_effect=lambda **kw: object()), \
                 patch("psgrits.cli.fulfill", side_effect=deliver), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                status = main(["download", "--candidates", "unused.csv", "--aois", "unused.json",
                               "--output", folder, "--workers", "2", "--execute"])
        return status, peak, clients, completed

    def test_concurrent_orders_are_bounded_deduplicated_and_clients_isolated(self):
        status, peak, clients, completed = self.run_batch()
        self.assertEqual(status, 0)
        self.assertEqual(peak, 2)
        self.assertEqual(len(completed), 4)
        self.assertEqual(len({id(client) for client in clients}), 4)

    def test_one_failure_retains_other_completions_and_returns_failure(self):
        status, peak, clients, completed = self.run_batch(fail=True)
        self.assertEqual(status, 1)
        self.assertEqual(len(completed), 3)

    def test_shared_request_budget_spaces_calls(self):
        now = [0.0]
        starts = []

        def sleep(seconds):
            now[0] += seconds

        with patch("psgrits.cli.time.monotonic", side_effect=lambda: now[0]), \
             patch("psgrits.cli.time.sleep", side_effect=sleep):
            pacer = _RequestPacer()
            for _ in range(3):
                pacer()
                starts.append(now[0])
        self.assertEqual(starts, [0.0, 0.5, 1.0])
