"""Small RGB preview for archived PSScene TIFF assets."""

from __future__ import annotations

import json
from pathlib import Path

from .scene_index import current_snapshot


def render_preview(*, root: Path, asset_id: str, output: Path,
                   snapshot: str | None = None, stretch: str = "none", max_size: int = 2048) -> dict:
    if stretch not in {"none", "p2-p98"}:
        raise ValueError("stretch must be none or p2-p98")
    import numpy as np
    import pyarrow.parquet as pq
    import rasterio
    from PIL import Image
    frozen = current_snapshot(root, snapshot)
    assets = [row for row in pq.read_table(frozen / "assets.parquet").to_pylist()
              if row["asset_id"] == asset_id]
    if len(assets) != 1:
        raise KeyError(asset_id)
    asset = assets[0]
    bands = pq.read_table(frozen / "bands.parquet").to_pylist()
    names = {row["band_name"]: row["band_index"] for row in bands if row["asset_id"] == asset_id}
    rgb = [names[name] for name in ("red", "green", "blue")]
    with rasterio.open(root / asset["relative_path"]) as source:
        scale = max(source.width / max_size, source.height / max_size, 1)
        width, height = max(1, round(source.width / scale)), max(1, round(source.height / scale))
        values = source.read(rgb, out_shape=(3, height, width), resampling=rasterio.enums.Resampling.average)
    original_dtype = values.dtype
    values = values.astype("float32")
    if stretch == "p2-p98":
        for index in range(3):
            low, high = np.percentile(values[index], (2, 98))
            values[index] = np.clip((values[index] - low) / max(high - low, 1e-12), 0, 1) * 255
    else:
        maximum = np.iinfo(original_dtype).max if np.issubdtype(original_dtype, np.integer) \
            else (float(np.nanmax(values)) or 1.0)
        if maximum > 255:
            values = np.clip(values / maximum * 255, 0, 255)
    image = np.moveaxis(values.astype("uint8"), 0, -1)
    output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(image, mode="RGB").save(output)
    display_mapping = ("per_band_percentile_2_98" if stretch == "p2-p98" else
                       "linear_source_dtype_range_to_uint8")
    sidecar = {"asset_id": asset_id, "snapshot": frozen.name, "profile_band_order": rgb,
               "stretch": stretch, "display_mapping": display_mapping,
               "percentile_stretch": stretch == "p2-p98", "gamma": None,
               "max_size": max_size, "output_shape": [height, width]}
    output.with_suffix(".json").write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
    return sidecar
