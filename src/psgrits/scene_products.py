"""Frozen PSScene product profiles and raster grid identity."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable


PROFILES = {
    "sr8": {
        "item_type": "PSScene",
        "product_bundle": "analytic_8b_sr_udm2",
        "image_asset_type": "ortho_analytic_8b_sr",
        "quality_asset_type": "ortho_udm2",
        "xml_asset_type": "ortho_analytic_8b_xml",
        "bands": ("coastal_blue", "blue", "green_i", "green", "yellow", "red", "red_edge", "nir"),
        "required_roles": ("image", "quality", "xml", "metadata"),
    },
    "sr4": {
        "item_type": "PSScene",
        "product_bundle": "analytic_sr_udm2",
        "image_asset_type": "ortho_analytic_4b_sr",
        "quality_asset_type": "ortho_udm2",
        "xml_asset_type": "ortho_analytic_4b_xml",
        "bands": ("blue", "green", "red", "nir"),
        "required_roles": ("image", "quality", "xml", "metadata"),
    },
    "visual": {
        "item_type": "PSScene",
        "product_bundle": "visual",
        "image_asset_type": "ortho_visual",
        "quality_asset_type": None,
        "xml_asset_type": None,
        "bands": ("red", "green", "blue"),
        "required_roles": ("image", "metadata"),
    },
}

TRANSFORM_ENCODING = "affine_a_b_c_d_e_f"


def profile_config(profile: str) -> dict:
    """Return an independent copy of a supported profile."""
    if profile not in PROFILES:
        raise ValueError(f"Unsupported scene profile: {profile}")
    value = PROFILES[profile]
    return {key: tuple(item) if isinstance(item, tuple) else item for key, item in value.items()}


def canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def affine6(values: Iterable[float]) -> tuple[float, float, float, float, float, float]:
    """Normalize Rasterio's (a,b,c,d,e,f) affine encoding."""
    data = tuple(float(value) for value in values)
    if len(data) not in {6, 9}:
        raise ValueError("Affine transform must contain six coefficients")
    result = data[:6]
    if not all(value == value and abs(value) != float("inf") for value in result):
        raise ValueError("Affine transform contains a non-finite coefficient")
    return result


def grid_identity(crs_wkt: str, transform: Iterable[float], width: int, height: int) -> str:
    if not crs_wkt or width < 1 or height < 1:
        raise ValueError("Grid identity requires CRS and positive dimensions")
    return digest({
        "crs_wkt": crs_wkt,
        "transform_encoding": TRANSFORM_ENCODING,
        "transform": affine6(transform),
        "width": int(width),
        "height": int(height),
    })


def pixel_xy(transform: Iterable[float], row: float, col: float, *, center: bool = False) -> tuple[float, float]:
    a, b, c, d, e, f = affine6(transform)
    offset = 0.5 if center else 0.0
    column, line = col + offset, row + offset
    return a * column + b * line + c, d * column + e * line + f
