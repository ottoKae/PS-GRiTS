import hashlib
import io
import json
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import test_scene_cube_plan as fixtures

from psgrits.cli import main
from psgrits.scene_archive import SceneArchive
from psgrits.scene_cube import records, verify_archive
from psgrits.resource_guard import TransferBudget
from psgrits.scene_products import digest
from psgrits.scene_orders import fetch_plan


class LocalPlanet:
    """Orders transport double delivering actual fixture TIFF/UDM/XML/JSON bytes."""

    def __init__(self, donor):
        self.payloads, self.entries, self.orders = {}, {}, {}
        self.posts, self.downloads = [], Counter()
        self.block_scene = None
        with SceneArchive(donor).connect() as db:
            for row in db.execute("SELECT * FROM assets ORDER BY scene_key,role"):
                name = row["original_filename"]
                payload = (donor / row["relative_path"]).read_bytes()
                self.payloads[name] = payload
                self.entries[name] = {"path": name, "size": len(payload),
                    "digests": {"sha256": hashlib.sha256(payload).hexdigest()},
                    "annotations": {"planet/item_id": row["scene_key"].removeprefix("PSScene:"),
                                    "planet/asset_type": row["asset_type"]}}

    def json(self, method, url, body=None):
        if method == "POST":
            self.posts.append(body)
            order_id = f"local-{len(self.posts)}"
            selected = body["products"][0]["item_ids"]
            files = [entry for entry in self.entries.values()
                     if entry["annotations"]["planet/item_id"] in selected]
            manifest_name = f"{order_id}/manifest.json"
            self.payloads[manifest_name] = json.dumps({"files": files}).encode()
            self.orders[order_id] = {"id": order_id, "state": "success", "_links": {"results": [
                {"name": "manifest.json", "location": manifest_name},
                *[{"name": entry["path"], "location": entry["path"]} for entry in files]]}}
            return self.orders[order_id]
        if url.endswith("/assets"):
            return {name: {} for name in ("ortho_analytic_8b_sr", "ortho_udm2", "ortho_analytic_8b_xml")}
        return self.orders[url.rsplit("/", 1)[-1]]

    def open_download(self, location):
        self.downloads[location] += 1
        if self.block_scene and location.startswith(self.block_scene):
            raise OSError("fixture interrupted delivery")
        return io.BytesIO(self.payloads[location])


class SceneFetchCubeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        donor_folder = self.folder / "donor"
        donor_folder.mkdir()
        donor, _, _ = fixtures.source_fixture(donor_folder)
        source_folder = self.folder / "receiver"
        source_folder.mkdir()
        with patch.object(fixtures, "add_observation"):
            self.source, self.plan, self.grid = fixtures.source_fixture(source_folder)
        self.client = LocalPlanet(donor)
        self.cube = self.folder / "cube"
        self.grid_path = self.folder / "grid.json"
        self.grid_path.write_text(json.dumps(self.grid), "utf-8")
        self.args = ["scene-fetch", "--plan", str(self.source / "plans" / self.plan["plan_id"] / "plan.json"),
                     "--output", str(self.source), "--max-items", "1", "--poll-seconds", "1",
                     "--max-wait-seconds", "1"]
        self.cube_args = ["--cube-output", str(self.cube), "--grid", str(self.grid_path),
                          "--budget-gib", "0.01", "--chunk-size", "4", "--min-free-gib", "0"]

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = main(args)
        return status, json.loads(stdout.getvalue()) if stdout.getvalue() else None, stderr.getvalue()

    def test_preview_has_no_client_orders_cube_plan_or_store(self):
        with patch("psgrits.cli._client") as client_factory:
            code, result, error = self.run_cli(self.args + self.cube_args)
        self.assertEqual(code, 0, error)
        client_factory.assert_not_called()
        self.assertFalse(result["cube"]["execute"])
        self.assertEqual(result["cube"]["batch_scene_ids"], ["scene-1"])
        self.assertFalse(self.cube.exists())

    def test_only_first_batch_needed_and_following_batch_is_independent(self):
        with patch("psgrits.cli._client", return_value=self.client):
            code, result, error = self.run_cli(self.args + self.cube_args + ["--execute"])
            self.assertEqual(code, 0, error)
            self.assertFalse(result["complete"])
            self.assertEqual(len(records(self.cube)), 1)
            self.assertFalse(SceneArchive(self.source).status(self.plan["plan_id"])["complete"])
            code, result, error = self.run_cli(self.args + self.cube_args + ["--execute"])
        self.assertEqual(code, 0, error)
        self.assertTrue(result["complete"])
        self.assertEqual(len(records(self.cube)), 2)
        self.assertEqual(len(self.client.posts), 2)
        self.assertTrue(verify_archive(self.cube)["accepted"])

    def test_cube_failure_preserves_tiffs_and_retries_without_next_batch_order(self):
        with patch("psgrits.cli._client", return_value=self.client), patch(
                "psgrits.scene_cube.ingest_plan", side_effect=OSError("fixture disk interruption")):
            code, _, error = self.run_cli(self.args + self.cube_args + ["--execute"])
        self.assertEqual(code, 1)
        self.assertIn("TIFFs remain preserved", error)
        before = self.client.downloads.copy()
        with SceneArchive(self.source).connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 1)
        with patch("psgrits.cli._client") as client_factory:
            code, result, error = self.run_cli(self.args + self.cube_args + ["--execute"])
        self.assertEqual(code, 0, error)
        client_factory.assert_not_called()
        self.assertEqual(before, self.client.downloads)
        self.assertEqual(len(self.client.posts), 1)
        self.assertEqual(len(records(self.cube)), 1)
        self.assertTrue(result["cube"]["executed"])
        self.assertFalse(result["complete"])

    def test_partial_delivery_reuses_order_and_verified_asset_bytes(self):
        args = [*self.args, "--max-items", "2", *self.cube_args, "--execute"]
        self.client.block_scene = "scene-2"
        with patch("psgrits.cli._client", return_value=self.client):
            code, _, _ = self.run_cli(args)
        self.assertEqual(code, 1)
        first_scene_reads = {name: count for name, count in self.client.downloads.items() if name.startswith("scene-1")}
        self.assertEqual(len(first_scene_reads), 4)
        self.client.block_scene = None
        with patch("psgrits.cli._client", return_value=self.client):
            code, result, error = self.run_cli(args)
        self.assertEqual(code, 0, error)
        self.assertTrue(result["complete"])
        self.assertEqual(len(self.client.posts), 1)
        self.assertEqual(first_scene_reads, {name: self.client.downloads[name] for name in first_scene_reads})
        self.assertEqual(len(records(self.cube)), 2)

    def test_mixed_existing_batch_only_orders_missing_scenes_and_resumes_that_subset(self):
        with patch("psgrits.cli._client", return_value=self.client):
            code, _, error = self.run_cli(self.args + ["--execute"])
        self.assertEqual(code, 0, error)
        before = {name: count for name, count in self.client.downloads.items() if name.startswith("scene-1")}
        args = [*self.args, "--max-items", "2", *self.cube_args]
        with patch("psgrits.cli._client") as client_factory:
            code, preview, error = self.run_cli(args)
        self.assertEqual(code, 0, error)
        client_factory.assert_not_called()
        self.assertEqual(preview["scene_ids"], ["scene-2"])
        self.assertEqual(preview["cube"]["batch_scene_ids"], ["scene-1", "scene-2"])
        self.assertEqual(preview["cube"]["download_scene_ids"], ["scene-2"])
        self.client.block_scene = "scene-2"
        with patch("psgrits.cli._client", return_value=self.client):
            code, _, _ = self.run_cli(args + ["--execute"])
        self.assertEqual(code, 1)
        checkpoint = json.loads(next((self.cube / "workflows").glob("*.json")).read_text("utf-8"))
        self.assertEqual(checkpoint["download_scene_ids"], ["scene-2"])
        self.client.block_scene = None
        with patch("psgrits.cli._client", return_value=self.client):
            code, result, error = self.run_cli(args + ["--execute"])
        self.assertEqual(code, 0, error)
        self.assertEqual([order["products"][0]["item_ids"] for order in self.client.posts], [["scene-1"], ["scene-2"]])
        self.assertEqual(result["scene_ids"], ["scene-2"])
        self.assertEqual(result["cube"]["batch_scene_ids"], ["scene-1", "scene-2"])
        self.assertEqual(before, {name: self.client.downloads[name] for name in before})
        self.assertEqual(len(records(self.cube)), 2)

    def test_all_existing_tiffs_build_without_client_or_download(self):
        with patch("psgrits.cli._client", return_value=self.client):
            code, _, error = self.run_cli(self.args + ["--max-items", "2", "--execute"])
        self.assertEqual(code, 0, error)
        before = self.client.downloads.copy()
        with patch("psgrits.cli._client") as client_factory:
            code, result, error = self.run_cli(self.args + ["--max-items", "2"] + self.cube_args + ["--execute"])
        self.assertEqual(code, 0, error)
        client_factory.assert_not_called()
        self.assertEqual(result["scene_ids"], [])
        self.assertEqual(result["cube"]["download_scene_ids"], [])
        self.assertEqual(len(self.client.posts), 1)
        self.assertEqual(before, self.client.downloads)
        self.assertEqual(len(records(self.cube)), 2)

    def test_legacy_checkpoint_preserves_original_request_after_partial_commit(self):
        original_commit = SceneArchive.commit_observation

        def interrupt_commit(archive, **kwargs):
            if kwargs["scene_id"] == "scene-2":
                raise OSError("fixture interruption after scene-1 commit")
            return original_commit(archive, **kwargs)

        args = [*self.args, "--max-items", "2", *self.cube_args, "--execute"]
        with patch("psgrits.cli._client", return_value=self.client), patch.object(
                SceneArchive, "commit_observation", interrupt_commit):
            code, _, _ = self.run_cli(args)
        self.assertEqual(code, 1)
        path = next((self.cube / "workflows").glob("*.json"))
        state = json.loads(path.read_text("utf-8"))
        state.pop("download_scene_ids")
        state["state_sha256"] = digest({key: value for key, value in state.items() if key != "state_sha256"})
        path.write_text(json.dumps(state), "utf-8")
        with patch("psgrits.cli._client", return_value=self.client):
            code, _, error = self.run_cli(args)
        self.assertEqual(code, 0, error)
        self.assertEqual([order["products"][0]["item_ids"] for order in self.client.posts], [["scene-1", "scene-2"]])
        self.assertEqual(len(records(self.cube)), 2)

    def test_tiff_partial_commit_resumes_original_batch_after_max_items_changes(self):
        archive = SceneArchive(self.source)
        original_commit = archive.commit_observation

        def interrupt_commit(**kwargs):
            if kwargs["scene_id"] == "scene-2":
                raise OSError("fixture interruption after scene-1 commit")
            return original_commit(**kwargs)

        with patch.object(archive, "commit_observation", side_effect=interrupt_commit):
            with self.assertRaisesRegex(OSError, "after scene-1"):
                fetch_plan(self.client, archive=archive, plan=self.plan, max_items=2,
                           poll_seconds=1, max_wait_seconds=1, execute=True)
        before = self.client.downloads.copy()
        preview = fetch_plan(None, archive=archive, plan=self.plan, max_items=1,
                             poll_seconds=1, max_wait_seconds=1, execute=False)
        self.assertEqual(preview["scene_ids"], ["scene-1", "scene-2"])
        result = fetch_plan(self.client, archive=archive, plan=self.plan, max_items=1,
                            poll_seconds=1, max_wait_seconds=1, execute=True)
        self.assertEqual(result["order_id"], "local-1")
        self.assertEqual([order["products"][0]["item_ids"] for order in self.client.posts],
                         [["scene-1", "scene-2"]])
        self.assertEqual({name: count for name, count in before.items() if name != "local-1/manifest.json"},
                         {name: count for name, count in self.client.downloads.items()
                          if name != "local-1/manifest.json"})
        self.assertTrue(archive.status(self.plan["plan_id"])["complete"])
        with archive.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM submissions").fetchone()[0], "verified")

    def test_delivery_map_failure_resumes_order_after_all_observations_committed(self):
        args = [*self.args, "--max-items", "2", *self.cube_args, "--execute"]
        with patch("psgrits.cli._client", return_value=self.client), patch(
                "pyarrow.parquet.write_table", side_effect=OSError("fixture delivery map write failure")):
            code, _, error = self.run_cli(args)
        self.assertEqual(code, 1)
        self.assertIn("delivery map write failure", error)
        self.assertTrue(SceneArchive(self.source).status(self.plan["plan_id"])["complete"])
        with patch("psgrits.cli._client", return_value=self.client):
            code, result, error = self.run_cli(args)
        self.assertEqual(code, 0, error)
        self.assertTrue(result["complete"])
        self.assertEqual(len(self.client.posts), 1)
        self.assertEqual(len(records(self.cube)), 2)

    def test_manifest_cannot_deliver_non_sr_image_for_sr8_plan(self):
        for entry in self.client.entries.values():
            if entry["annotations"]["planet/asset_type"] == "ortho_analytic_8b_sr":
                entry["annotations"]["planet/asset_type"] = "ortho_analytic_8b"
        archive = SceneArchive(self.source)
        with self.assertRaisesRegex(ValueError, "sr8 image asset type mismatch"):
            fetch_plan(self.client, archive=archive, plan=self.plan, max_items=2,
                       poll_seconds=1, max_wait_seconds=1, execute=True)
        with archive.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM assets WHERE role='image'").fetchone()[0], 0)

    def test_invalid_grid_or_conflicting_roots_fail_before_client_creation(self):
        wrong_grid = ["--cube-output", str(self.cube), "--utm-epsg", "32631", "--budget-gib", "0.01",
                      "--min-free-gib", "0"]
        with patch("psgrits.cli._client") as client_factory:
            code, _, error = self.run_cli(self.args + wrong_grid + ["--execute"])
            self.assertEqual(code, 1)
            self.assertIn("UTM longitude zone", error)
            code, _, error = self.run_cli(self.args + self.cube_args + [
                "--cube-output", str(self.source / "derived"), "--execute"])
        self.assertEqual(code, 1)
        self.assertIn("non-nested", error)
        client_factory.assert_not_called()
        self.assertFalse(self.cube.exists())

    def test_changed_manifest_cannot_relabel_a_previously_verified_delivery(self):
        args = [*self.args, "--max-items", "2", *self.cube_args, "--execute"]
        self.client.block_scene = "scene-2"
        with patch("psgrits.cli._client", return_value=self.client):
            code, _, _ = self.run_cli(args)
        self.assertEqual(code, 1)
        manifest = json.loads(self.client.payloads["local-1/manifest.json"])
        manifest["files"][0]["digests"]["sha256"] = "0" * 64
        self.client.payloads["local-1/manifest.json"] = json.dumps(manifest).encode()
        self.client.block_scene = None
        with patch("psgrits.cli._client", return_value=self.client):
            code, _, error = self.run_cli(args)
        self.assertEqual(code, 1)
        self.assertIn("Previously saved order manifest changed", error)
        self.assertEqual(len(self.client.posts), 1)
        with SceneArchive(self.source).connect() as db:
            self.assertNotEqual(db.execute("SELECT provider_digest FROM delivery_refs ORDER BY provider_path").fetchone()[0], "0" * 64)

    def test_impossible_budget_or_nonintersecting_grid_fail_before_client_creation(self):
        with patch("psgrits.cli._client") as client_factory:
            code, _, error = self.run_cli(self.args + self.cube_args + ["--budget-gib", "0.000000001", "--execute"])
            self.assertEqual(code, 1)
            self.assertIn("minimum planned slice", error)
            remote = dict(self.grid)
            remote["transform"] = [3, 0, 600000, 0, -3, 1000000]
            self.grid_path.write_text(json.dumps(remote), "utf-8")
            code, _, error = self.run_cli(self.args + self.cube_args + ["--execute"])
        self.assertEqual(code, 1)
        self.assertIn("no positive-area intersection", error)
        client_factory.assert_not_called()
        self.assertFalse(self.cube.exists())

    def test_exhausted_source_budget_blocks_new_orders(self):
        budget = TransferBudget(self.source, canary_id=self.plan["plan_id"],
                                budget_bytes=self.plan["budget"]["hard_source_byte_upper_bound"])
        attempt = budget.reserve("fixture", budget.budget_bytes)
        budget.record(attempt, budget.budget_bytes)
        budget.finish(attempt, state="committed")
        with patch("psgrits.cli._client") as client_factory:
            code, _, error = self.run_cli(self.args + self.cube_args + ["--execute"])
        self.assertEqual(code, 1)
        self.assertIn("source-transfer budget is exhausted", error)
        client_factory.assert_not_called()

    def test_checkpoint_tampering_is_rejected_before_client_creation(self):
        with patch("psgrits.cli._client", return_value=self.client), patch(
                "psgrits.scene_cube.ingest_plan", side_effect=OSError("fixture interruption")):
            self.run_cli(self.args + self.cube_args + ["--execute"])
        path = next((self.cube / "workflows").glob("*.json"))
        state = json.loads(path.read_text("utf-8"))
        state["phase"] = "ready"
        path.write_text(json.dumps(state), "utf-8")
        with patch("psgrits.cli._client") as client_factory:
            code, _, error = self.run_cli(self.args + self.cube_args + ["--execute"])
        self.assertEqual(code, 1)
        self.assertIn("checkpoint content hash", error)
        client_factory.assert_not_called()

    def test_rehashed_checkpoint_cannot_substitute_another_selected_batch(self):
        archive = SceneArchive(self.source)
        fixtures.add_observation(archive, "scene-1", 1)
        other_id = fixtures.add_observation(archive, "scene-2", 2)
        with patch("psgrits.scene_cube.ingest_plan", side_effect=OSError("fixture interruption")):
            code, _, _ = self.run_cli(self.args + self.cube_args + ["--execute"])
        self.assertEqual(code, 1)
        path = next((self.cube / "workflows").glob("*.json"))
        state = json.loads(path.read_text("utf-8"))
        state["observation_ids"] = [other_id]
        state["state_sha256"] = digest({key: value for key, value in state.items() if key != "state_sha256"})
        path.write_text(json.dumps(state), "utf-8")
        with patch("psgrits.cli._client") as client_factory:
            code, _, error = self.run_cli(self.args + self.cube_args + ["--execute"])
        self.assertEqual(code, 1)
        self.assertIn("observations differ from the checkpoint's download batch", error)
        client_factory.assert_not_called()

    def test_tiff_only_remains_compatible(self):
        with patch("psgrits.cli._client", return_value=self.client):
            code, result, error = self.run_cli(self.args + ["--execute"])
        self.assertEqual(code, 0, error)
        self.assertEqual(result["observations"], 1)
        self.assertIn("snapshot", result)
        self.assertNotIn("cube", result)
        self.assertEqual(len(self.client.posts), 1)
        self.assertFalse(self.cube.exists())


if __name__ == "__main__":
    unittest.main()
