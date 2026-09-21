"""Run the small offline integrity check: memory TIFF -> Zarr -> unchanged RGBA.

Run with the project's Python after installing ``.[quad]``. Only synthetic
pixels are used; no API key, network request or production archive is needed.
"""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import rasterio
import zarr
from rasterio.enums import ColorInterp
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

import preview_zarr
from psgrits.cube import active_components, ingest_raster, verify_active_components
from psgrits.cog_quads import fetch_cog
from psgrits.cli import main as cli_main


def raster_bytes(pixels: np.ndarray, driver: str = "GTiff") -> tuple[bytes, np.ndarray]:
    with MemoryFile() as memory:
        with memory.open(driver=driver, width=24, height=24, count=4, dtype="uint8",
                         crs="EPSG:3857", transform=from_origin(0, 24, 1, 1)) as src:
            src.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
            src.write(pixels)
        with memory.open() as src:
            masks = src.read_masks()
        return bytes(memory.getbuffer()), masks


def main() -> int:
    project = Path(__file__).resolve().parents[1]
    workspace = next((parent for parent in project.parents if (parent / ".agents").is_dir()), project)
    temporary = workspace / ".tmp" / "tests" / "psgrits"
    temporary.mkdir(parents=True, exist_ok=True)
    pixels = (np.arange(4 * 24 * 24).reshape(4, 24, 24) % 256).astype("uint8")
    pixels[:3, ::2, ::2], pixels[:3, 1::2, 1::2] = 255, 0
    pixels[3] = np.tile(np.asarray([0, 1, 64, 128, 254, 255], dtype="uint8"), (24, 4))
    data, masks = raster_bytes(pixels)
    changed = pixels.copy()
    changed[0, 0, 1] = 73
    revised, _ = raster_bytes(changed)

    with tempfile.TemporaryDirectory(prefix="check-", dir=temporary) as folder:
        root = Path(folder)

        def ingest(month: str, source: bytes = data, digest: str | None = None) -> dict:
            product = {"series_id": "OFFLINE", "mosaic_id": "M" + month.replace("-", ""),
                       "quad_id": "Q1", "month": month}
            manifest = {"path": "mosaic/Q1_quad.tif", "size": len(source),
                        "digests": {"sha256": digest or hashlib.sha256(source).hexdigest()}}
            return ingest_raster(io.BytesIO(source), root=root, product=product, component="image",
                                 manifest_entry=manifest, chunk_size=8)

        january = ingest("2026-01")
        march = ingest("2026-03")
        february = ingest("2026-02")
        assert ingest("2026-01")["status"] == "reused"
        assert january["store_path"] == february["store_path"] == march["store_path"]
        store = root / january["store_path"]
        cube = zarr.open_group(str(store), mode="r")
        np.testing.assert_array_equal(cube["time"][:3], [202601, 202602, 202603])
        for index in range(1, 5):
            for slot in range(3):
                np.testing.assert_array_equal(cube[f"image/band_{index}"][slot], pixels[index - 1])
                np.testing.assert_array_equal(cube[f"image/mask_{index}"][slot], masks[index - 1])
            assert bool(cube[f"image/band_{index}"].filters) == (index <= 3)
        assert cube.attrs["width"] == 24 and cube.attrs["height"] == 24
        assert "Mercator" in cube.attrs["crs_wkt"]

        revision = ingest("2026-01", revised)
        assert revision["store_path"].startswith("revisions/")
        np.testing.assert_array_equal(cube["image/band_1"][0], pixels[0])
        revised_cube = zarr.open_group(str(root / revision["store_path"]), mode="r")
        np.testing.assert_array_equal(revised_cube["image/band_1"][0], changed[0])
        assert ingest("2026-01")["status"] == "reactivated"
        assert len(active_components(root)) == 3

        try:
            ingest("2026-04", digest="0" * 64)
        except RuntimeError as error:
            assert "SHA-256 mismatch" in str(error)
        else:
            raise AssertionError("A wrong source checksum was accepted")
        assert len(active_components(root)) == 3
        reports = verify_active_components(root)
        assert len(reports) == 3 and all(row["status"] == "verified" for row in reports)

        png = root / "preview.png"
        with patch("sys.argv", ["preview", "--store", str(store), "--month", "2026-01",
                                "--stretch", "none", "--output", str(png)]):
            assert preview_zarr.main() == 0
        with rasterio.open(png) as src:
            np.testing.assert_array_equal(src.read(), pixels)
            assert src.colorinterp[3] == ColorInterp.alpha
        assert not list(root.rglob("*.tif")) and not list(root.rglob("*.part"))

        damaged = zarr.open_group(str(store), mode="a")["image/band_1"]
        damaged[0, 0, 0] = 72
        assert any(row["status"] == "corrupt" for row in verify_active_components(root))

        analytic_store = root / "analytic.zarr"
        analytic = zarr.open_group(str(analytic_store), mode="w")
        analytic.attrs["band_count"] = 4
        analytic.create_array("time", data=np.asarray([202601], dtype="int32"))
        image = analytic.create_group("image")
        for band in range(1, 5):
            image.create_array(f"band_{band}", data=np.full((1, 2, 2), 1000, dtype="uint16"))
        rejected_png = root / "rejected.png"
        with patch("sys.argv", ["preview", "--store", str(analytic_store), "--month", "2026-01",
                                "--output", str(rejected_png)]):
            try:
                preview_zarr.main()
            except ValueError as error:
                assert "four-band uint8 Visual Basemap" in str(error)
            else:
                raise AssertionError("Analytic uint16 pixels were accepted by the Visual preview")
        assert not rejected_png.exists()

        # Original-file mode preserves encoded bytes, not just decoded pixels.
        original, _ = raster_bytes(pixels, driver="COG")
        product = {"series_id": "OFFLINE", "mosaic_id": "M202601", "mosaic_name": "offline",
                   "quad_id": "Q1", "month": "2026-01"}
        def response(*args, **kwargs):
            stream = io.BytesIO(original)
            stream.headers = {"Content-Length": str(len(original)), "Content-Type": "image/tiff"}
            return stream
        client = SimpleNamespace(api_key="offline-secret", opener=SimpleNamespace(open=response),
                                 json=lambda *args: {"id": "Q1", "_links": {
                                     "download": "https://example.invalid/file?signature=secret"}})
        originals = root / "originals"
        result = fetch_cog(client, product=product, root=originals)
        tif = originals / result["path"]
        assert tif.read_bytes() == original
        assert result["sha256"] == hashlib.sha256(original).hexdigest()
        receipt = tif.with_suffix(".json")
        assert "secret" not in receipt.read_text(encoding="utf-8")
        with patch.object(client, "json", side_effect=AssertionError("Unnecessary API request")):
            assert fetch_cog(client, product=product, root=originals)["status"] == "reused"
            # Recover an interruption after the verified part and receipt exist.
            result["state"] = "ready"
            receipt.write_text(json.dumps(result), encoding="utf-8")
            tif.replace(tif.with_suffix(".tif.part"))
            assert fetch_cog(client, product=product, root=originals)["status"] == "reused"
            assert tif.read_bytes() == original
            tif.write_bytes(original + b"corrupt")
            try:
                fetch_cog(client, product=product, root=originals)
            except RuntimeError as error:
                assert "SHA-256/length" in str(error)
            else:
                raise AssertionError("A damaged original COG was reused")
        assert tif.read_bytes() == original + b"corrupt"
        assert not list(originals.rglob("*.part"))

        # Exercise the real executor: a failed transfer must not drain 99 queued jobs.
        plan = {"products": [{**product, "quad_id": f"Q{i:03}"} for i in range(100)],
                "batches": [{"products": [{"mosaic_id": product["mosaic_id"],
                                            "quad_ids": [f"Q{i:03}" for i in range(100)]}]}]}
        for failure in (RuntimeError("offline failure"), KeyboardInterrupt()):
            release, started = Event(), []
            class ReleasingPool(ThreadPoolExecutor):
                def shutdown(self, wait=True, *, cancel_futures=False):
                    super().shutdown(wait=False, cancel_futures=cancel_futures)
                    release.set()  # Deterministically release any already-running jobs.
                    if wait:
                        super().shutdown(wait=True)
            def transfer(*args, product, **kwargs):
                started.append(product["quad_id"])
                if product["quad_id"] == "Q000":
                    raise failure
                release.wait()
                return {**product, "status": "downloaded", "source_bytes": 1}
            with (patch("psgrits.cli.ThreadPoolExecutor", ReleasingPool),
                  patch("psgrits.cli._client", return_value=client),
                  patch("psgrits.quads.load_plan", return_value=plan),
                  patch("psgrits.cog_quads.fetch_cog", side_effect=transfer),
                  redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
                try:
                    result = cli_main(["quad-fetch", "--plan", "offline.json", "--format", "cog",
                                       "--output", str(root / "queue-check"), "--execute"])
                except KeyboardInterrupt:
                    assert isinstance(failure, KeyboardInterrupt)
                else:
                    assert isinstance(failure, RuntimeError) and result == 1
            assert 1 <= len(started) < len(plan["products"]), "Queued downloads continued after failure"

    print("PASS: exact RGBA/masks, backfill, resume, revisions, checksums, corruption detection, "
          "uint16 preview refusal, no TIFF in Zarr mode, exact COG bytes and verified COG resume, "
          "queued download cancellation on failure/Ctrl+C.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
