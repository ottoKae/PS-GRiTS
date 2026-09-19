"""Write a small Visual Basemap RGBA PNG from one monthly Zarr slice.

The PNG is a display artifact only. The Zarr store remains the authoritative
archive and is never modified.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def _month_index(values, requested: str) -> int:
    target = int(requested.replace("-", ""))
    for index, value in enumerate(values):
        if int(value) == target:
            return index
    raise ValueError(f"Month {requested} is not present in the Zarr time axis")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True, help="Annual image Zarr store")
    parser.add_argument("--month", required=True, help="Month in YYYY-MM form")
    parser.add_argument("--output", type=Path, required=True, help="Preview PNG path")
    parser.add_argument("--max-size", type=int, default=1024,
                        help="Maximum output width/height; default: 1024")
    parser.add_argument("--stretch", choices=("none", "percentile"), default="none",
                        help="Display stretch; Visual Basemaps should normally use none")
    args = parser.parse_args()
    if args.max_size <= 0:
        parser.error("--max-size must be positive")

    import numpy as np
    import rasterio
    import zarr

    group = zarr.open_group(str(args.store), mode="r")
    index = _month_index(group["time"][:], args.month)
    image = group["image"]
    # Global Monthly is a Visual Basemap: band 1/2/3 are R/G/B and band 4
    # is alpha. Do not treat band 4 as NIR.
    names = ["band_1", "band_2", "band_3"]
    visual_names = names + ["band_4"]
    if (any(name not in image for name in visual_names)
            or group.attrs.get("band_count") != 4
            or any(image[name].dtype != np.dtype("uint8") for name in visual_names)):
        raise ValueError("This preview requires a four-band uint8 Visual Basemap (R/G/B/Alpha)")

    height, width = image[names[0]].shape[-2:]
    stride = max(1, int(np.ceil(max(height, width) / args.max_size)))
    rgb = np.stack([image[name][index, ::stride, ::stride] for name in names])
    alpha = np.asarray(image["band_4"][index, ::stride, ::stride])
    if args.stretch == "percentile":
        rgb = rgb.astype(np.float32)
        step_y, step_x = max(1, rgb.shape[1] // 512), max(1, rgb.shape[2] // 512)
        sample = rgb[:, ::step_y, ::step_x]
        valid = alpha[::step_y, ::step_x] > 0
        for band in range(3):
            finite = sample[band][valid & np.isfinite(sample[band])]
            if finite.size == 0:
                raise ValueError("The selected month contains no valid image pixels")
            low, high = np.percentile(finite, (2, 98))
            if high <= low:
                high = low + 1
            rgb[band] = np.clip((rgb[band] - low) * 255.0 / (high - low), 0, 255)
        rgb = np.clip(rgb, 0, 255).astype("uint8")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(args.output, "w", driver="PNG", width=rgb.shape[2],
                       height=rgb.shape[1], count=4, dtype="uint8") as dst:
        dst.write(rgb, indexes=[1, 2, 3])
        dst.write(alpha, 4)
    print(f"Wrote {args.output} ({rgb.shape[2]}x{rgb.shape[1]}) for {args.month}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
