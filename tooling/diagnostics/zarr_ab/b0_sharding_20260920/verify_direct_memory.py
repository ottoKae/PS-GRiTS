"""Verify the production direct-Quad path with a local in-memory HTTP response."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

import numpy as np
import rasterio

from psgrits.b0_archive import read_rgba, resolve_active
from psgrits.direct_quads import completed_direct_quads, fetch_quad
from psgrits.quad_quality import audit_quad_plan


class Response(io.BytesIO):
    def __init__(self, payload: bytes):
        super().__init__(payload)
        self.headers = {"Content-Length": str(len(payload))}


class Opener:
    def __init__(self, payload: bytes):
        self.payload = payload

    def open(self, request, timeout=120):
        return Response(self.payload)


class Client:
    api_key = ""

    def __init__(self, source: dict, payload: bytes):
        self.source = source
        self.opener = Opener(payload)

    def json(self, method: str, url: str):
        return {"id": self.source["quad_id"], "bbox": [], "percent_covered": 100,
                "_links": {"download": "https://local.invalid/quad.tif?signature=secret"}}


def main(args: argparse.Namespace) -> int:
    inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
    source = min(inventory, key=lambda row: int(row["source_bytes"]))
    payload = Path(source["path"]).read_bytes()
    product = {"series_id": "431b62a0-eaf9-45e7-acf1-d58278176d52",
               "mosaic_id": source["mosaic_id"], "mosaic_name": source["month"],
               "quad_id": source["quad_id"], "month": source["month"]}
    client = Client(source, payload)
    first = fetch_quad(client, product=product, root=args.output, archive_format="b0")
    second = fetch_quad(client, product=product, root=args.output, archive_format="b0")
    resolved = resolve_active(args.output, series_id=product["series_id"],
                              quad_id=product["quad_id"], month=product["month"],
                              layout_id=f"b0_c512_s{source['width']}")
    with rasterio.open(source["path"]) as dataset:
        expected = dataset.read((1, 2, 3, 4), window=rasterio.windows.Window(0, 0, 512, 512))
    actual = read_rgba(args.output, resolved, 0, 0, 512, 512)
    tiffs = [path for path in args.output.rglob("*") if path.is_file()
             and path.suffix.lower() in {".tif", ".tiff"}]
    completed = completed_direct_quads(args.output, product["series_id"])
    with rasterio.open(source["path"]) as dataset:
        from rasterio.warp import transform_bounds
        left, bottom, right, top = transform_bounds(dataset.crs, "EPSG:4326", *dataset.bounds)
    dx, dy = (right - left) / 4, (top - bottom) / 4
    geometry = {"type": "Polygon", "coordinates": [[
        [left + dx, bottom + dy], [right - dx, bottom + dy],
        [right - dx, top - dy], [left + dx, top - dy], [left + dx, bottom + dy]]]}
    plan = {"series_id": product["series_id"], "memberships": [{
        "plot_id": "LOCAL_TEST", "month": product["month"],
        "mosaic_id": product["mosaic_id"], "quad_id": product["quad_id"]}]}
    polygons = args.output / "research_polygons.geojson"
    polygons.write_text(json.dumps({"type": "FeatureCollection", "features": [{
        "type": "Feature", "properties": {"plot_id": "LOCAL_TEST"}, "geometry": geometry}]}) + "\n",
        encoding="utf-8")
    quality_rows = audit_quad_plan(root=args.output, plan=plan, research_polygons=polygons,
                                   report=args.output / "quality.csv")
    provenance_has_secret = any("secret" in path.read_text(encoding="utf-8")
                                for path in (args.output / "provenance").glob("*.json"))
    report = {"state": "passed", "first_status": first["status"],
              "second_status": second["status"], "second_source_bytes": second["source_bytes"],
              "window_mismatches": int(np.count_nonzero(actual != expected.transpose(1, 2, 0))),
              "local_tiff_artifacts": len(tiffs),
              "completed_registry_match": (product["mosaic_id"], product["quad_id"]) in completed,
              "archive_format": first["archive_format"],
              "quality_status": quality_rows[0]["status"],
              "provenance_has_url_secret": provenance_has_secret}
    report["state"] = "passed" if (report["first_status"] == "committed"
        and report["second_status"] == "reused" and report["second_source_bytes"] == 0
        and report["window_mismatches"] == 0 and report["local_tiff_artifacts"] == 0
        and report["completed_registry_match"]
        and report["quality_status"] == "missing_image_or_udm2"
        and not report["provenance_has_url_secret"]) else "failed"
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "acceptance.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["state"] == "passed" else 1


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--inventory", type=Path, required=True)
    result.add_argument("--output", type=Path, required=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
