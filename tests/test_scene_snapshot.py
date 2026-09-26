"""Publication interruption, transaction and immutable-index integrity regressions."""

import hashlib
import json
import multiprocessing
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

from psgrits import scene_index
from psgrits.cube import _store_lock
from psgrits.scene_archive import SceneArchive
from psgrits.scene_index import current_snapshot, publish_snapshot, read_snapshot
from psgrits.scene_verify import verify_plan


def hold_publisher_lock(root, ready):
    with _store_lock(Path(root) / "index" / ".publisher.lock"):
        ready.set()
        time.sleep(60)


class SceneSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.archive = SceneArchive(self.root)

    def rewrite_manifest(self, generation, manifest):
        """Re-sign test data so deeper validators, rather than the SHA guard, run."""
        content = json.dumps(manifest).encode()
        generation.joinpath("snapshot.json").write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        generation.joinpath("snapshot.sha256").write_text(digest, encoding="ascii")
        self.root.joinpath("index", "CURRENT.json").write_text(json.dumps({
            "generation": generation.name, "snapshot_sha256": digest}), encoding="utf-8")

    def test_legacy_pointer_and_pinned_generation_remain_readable(self):
        first = publish_snapshot(self.archive)
        first.joinpath("snapshot.sha256").unlink()
        self.root.joinpath("index", "CURRENT.json").write_text(json.dumps({
            "generation": first.name}), encoding="utf-8")
        self.assertEqual(current_snapshot(self.root), first)
        second = publish_snapshot(self.archive)
        self.assertEqual(current_snapshot(self.root), second)
        self.assertEqual(current_snapshot(self.root, first.name), first)
        digest = hashlib.sha256(first.joinpath("snapshot.json").read_bytes()).hexdigest()
        _, manifest, tables = read_snapshot(self.root, first.name, expected_manifest_sha256=digest)
        self.assertEqual(manifest["generation"], first.name)
        self.assertEqual(set(tables), set(scene_index.TABLES))
        with self.assertRaisesRegex(ValueError, "manifest SHA256"):
            read_snapshot(self.root, first.name, expected_manifest_sha256="0" * 64)

    def test_reopen_detects_manifest_and_table_tampering(self):
        generation = publish_snapshot(self.archive)
        self.assertEqual(current_snapshot(self.root), generation)
        manifest = generation / "snapshot.json"
        manifest.write_bytes(manifest.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "manifest SHA256"):
            current_snapshot(self.root)
        generation = publish_snapshot(self.archive)
        table = generation / "assets.parquet"
        table.write_bytes(table.read_bytes() + b"x")
        with self.assertRaisesRegex(ValueError, "table SHA256.*assets"):
            current_snapshot(self.root, generation.name)

    def test_schema_count_path_and_relationship_checks(self):
        for change, error in (("count", "row count"), ("schema", "schema"),
                              ("path", "archive-relative path"), ("relation", "missing window")):
            with self.subTest(change=change):
                generation = publish_snapshot(self.archive)
                manifest = json.loads(generation.joinpath("snapshot.json").read_text())
                if change == "count":
                    manifest["table_rows"]["assets"] = 1
                else:
                    name = "memberships" if change == "relation" else "assets"
                    if change == "schema":
                        table = pa.table({"wrong": []})
                    elif change == "path":
                        table = pa.Table.from_pylist([{"asset_id": "asset", "relative_path": "../outside.tif"}],
                                                    schema=scene_index._schemas()[name])
                    else:
                        table = pa.Table.from_pylist([{
                            "plan_id": "plan", "input_id": "input", "plot_id": "plot",
                            "geometry_version": "geom", "window_id": "window", "scene_key": "scene",
                            "profile": "sr8", "observation_processing_id": "processing", "selected": True,
                        }], schema=scene_index._schemas()[name])
                    file = generation / f"{name}.parquet"
                    pq.write_table(table, file)
                    manifest["table_sha256"][file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
                    manifest["table_rows"][name] = table.num_rows
                self.rewrite_manifest(generation, manifest)
                with self.assertRaisesRegex(ValueError, error):
                    current_snapshot(self.root)
        for invalid in ("../outside", "C:\\outside", "unpublished.writing", "/absolute"):
            with self.assertRaisesRegex(ValueError, "generation"):
                current_snapshot(self.root, invalid)

    def test_all_tables_use_one_sqlite_read_transaction(self):
        with self.archive.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
        original = scene_index._rows
        inserted = False

        def insert_between_reads(db, table):
            nonlocal inserted
            self.assertTrue(db.in_transaction)
            if not inserted:
                inserted = True
                with self.archive.connect() as writer:
                    writer.execute("""INSERT INTO scenes
                        (scene_key,metadata_sha256,metadata_relpath,is_active_metadata)
                        VALUES ('scene','hash','objects/metadata.json',1)""")
            return original(db, table)

        with patch.object(scene_index, "_rows", side_effect=insert_between_reads):
            old = publish_snapshot(self.archive)
        self.assertEqual(read_snapshot(self.root, old.name)[2]["scenes"], [])
        new = publish_snapshot(self.archive)
        self.assertEqual(len(read_snapshot(self.root, new.name)[2]["scenes"]), 1)

    def test_failed_publication_preserves_pointer_and_lock_is_reusable(self):
        first = publish_snapshot(self.archive)
        with patch.object(scene_index, "_write_parquet", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                publish_snapshot(self.archive)
        self.assertEqual(current_snapshot(self.root), first)
        self.assertFalse(list(self.root.joinpath("index", "snapshots").glob("*.writing")))
        self.assertNotEqual(publish_snapshot(self.archive), first)

    def test_terminated_publisher_releases_os_lock(self):
        context = multiprocessing.get_context("spawn")
        ready = context.Event()
        process = context.Process(target=hold_publisher_lock, args=(str(self.root), ready))
        process.start()
        try:
            self.assertTrue(ready.wait(15), "publisher subprocess did not acquire lock")
        finally:
            process.terminate()
            process.join(10)
        self.assertFalse(process.is_alive())
        self.assertTrue(self.root.joinpath("index", ".publisher.lock").exists())
        generation = publish_snapshot(self.archive)
        self.assertEqual(current_snapshot(self.root), generation)

    def test_verifier_rejects_complete_live_plan_absent_from_pinned_snapshot(self):
        generation = publish_snapshot(self.archive)
        self.root.joinpath("index", "CURRENT.json").unlink()
        with patch.object(self.archive, "status", return_value={"complete": True}):
            report = verify_plan(self.archive, "later-plan", snapshot=generation.name)
        self.assertFalse(report["accepted"])
        self.assertFalse(report["snapshot_complete"])

    def test_wrong_profile_asset_is_rejected_by_publication_and_pinned_reader(self):
        from test_scene_cube_plan import source_fixture

        self.root, plan, _ = source_fixture(self.root, downloaded=(1,))
        self.archive = SceneArchive(self.root)
        generation = current_snapshot(self.root)
        with self.archive.connect() as db:
            db.execute("UPDATE assets SET asset_type='ortho_analytic_8b' WHERE role='image'")
        with self.assertRaisesRegex(ValueError, "sr8 image asset type mismatch"):
            publish_snapshot(self.archive)
        self.assertEqual(current_snapshot(self.root), generation)
        path = generation / "assets.parquet"
        table = pq.read_table(path)
        rows = table.to_pylist()
        for row in rows:
            if row["role"] == "image":
                row["asset_type"] = "ortho_analytic_8b"
        pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), path)
        manifest = json.loads(generation.joinpath("snapshot.json").read_text())
        manifest["table_sha256"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.rewrite_manifest(generation, manifest)
        with self.assertRaisesRegex(ValueError, "sr8 image asset type mismatch"):
            read_snapshot(self.root, generation.name)
        with self.assertRaisesRegex(ValueError, "sr8 image asset type mismatch"):
            verify_plan(self.archive, plan["plan_id"], snapshot=generation.name)


if __name__ == "__main__":
    unittest.main()
