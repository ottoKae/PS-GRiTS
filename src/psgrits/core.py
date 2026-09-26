"""Catalog selection and order delivery. No API call is made on import."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

API = "https://api.planet.com"


class PlanetAPIError(RuntimeError):
    def __init__(self, status_code: int, path: str, detail: str = ""):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Planet API HTTP {status_code} at {path}" +
                         (f": {detail}" if detail else ""))


def retry_after_seconds(value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse Planet's Retry-After seconds or HTTP-date form."""
    if not value:
        return None
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        try:
            target = parsedate_to_datetime(value).astimezone(timezone.utc)
            current = now or datetime.now(timezone.utc)
            return max(0.0, (target - current).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


COLUMNS = (
    "candidate_id", "window_ids", "plot_id", "aoi_id", "source_kind", "source_id",
    "mosaic_name", "acquired_utc", "period_start", "period_end", "footprint_overlap",
    "scene_cloud_cover", "assets_available", "download_permission", "selected",
    "selection_reason",
)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path: Path, rows: list[dict[str, str]], columns: tuple[str, ...] = COLUMNS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def window_bounds(row: dict[str, str]) -> tuple[str, str]:
    start = date.fromisoformat(row["start_date"])
    end = date.fromisoformat(row["end_date"])
    if end < start:
        raise ValueError(f"{row['window_id']}: end_date earlier than start_date")
    return start.isoformat() + "T00:00:00Z", (end + timedelta(days=1)).isoformat() + "T00:00:00Z"


def intersects(start: str, end: str, left: str, right: str) -> bool:
    """Whether an inclusive catalog period intersects a half-open requested period."""
    return parse_utc(start) < parse_utc(right) and parse_utc(end) >= parse_utc(left)


def load_aois(path: Path) -> dict[str, dict]:
    collection = json.loads(path.read_text(encoding="utf-8-sig"))
    if collection.get("type") != "FeatureCollection":
        raise ValueError("AOIs must be a WGS84 GeoJSON FeatureCollection")
    aois = {}
    for feature in collection["features"]:
        props = feature.get("properties") or {}
        plot_id = str(props.get("plot_id", "")).strip()
        geometry = feature.get("geometry") or {}
        if not plot_id or plot_id in aois:
            raise ValueError("Each AOI must have a unique properties.plot_id")
        if geometry.get("type") not in {"Polygon", "MultiPolygon"}:
            raise ValueError(f"{plot_id}: polygon or multipolygon required")
        coords = geometry.get("coordinates") or []
        if not coords:
            raise ValueError(f"{plot_id}: empty geometry")
        rings = [coords] if geometry["type"] == "Polygon" else coords
        if any(len(polygon) != 1 or len(polygon[0]) < 4 or polygon[0][0] != polygon[0][-1] for polygon in rings):
            raise ValueError(f"{plot_id}: each polygon needs one closed outer ring without holes")
        def vertices(value):
            if value and isinstance(value[0], (int, float)):
                yield value
            else:
                for part in value:
                    yield from vertices(part)
        points = list(vertices(coords))
        if len(points) > 1500 or any(len(p) < 2 or not (-180 <= p[0] <= 180 and -90 <= p[1] <= 90) for p in points):
            raise ValueError(f"{plot_id}: invalid lon/lat coordinates or over 1,500 vertices")
        aois[plot_id] = {"aoi_id": str(props.get("aoi_id") or plot_id), "geometry": geometry}
    return aois


def load_windows(path: Path, aois: dict[str, dict]) -> list[dict[str, str]]:
    rows = read_csv(path)
    seen = set()
    for row in rows:
        required = ("window_id", "plot_id", "source_kind", "start_date", "end_date")
        if any(not row.get(name) for name in required):
            raise ValueError(f"time_windows.csv requires {', '.join(required)}")
        if row["window_id"] in seen or row["plot_id"] not in aois:
            raise ValueError(f"duplicate window ID or missing AOI: {row['window_id']}")
        if row["source_kind"] not in {"basemaps", "scenes"}:
            raise ValueError(f"{row['window_id']}: source_kind must be basemaps or scenes")
        window_bounds(row)
        seen.add(row["window_id"])
    return rows


def _https_url(url: str):
    parsed = urlparse(url)
    if (parsed.scheme != "https" or not parsed.hostname or
            parsed.username is not None or parsed.password is not None):
        raise ValueError("Planet requests require HTTPS URLs without embedded credentials")
    # Evaluate port here so malformed ports are rejected before any request.
    parsed.port
    return parsed


def _planet_origin(parsed) -> bool:
    return (parsed.scheme == "https" and parsed.hostname == "api.planet.com" and
            parsed.port in {None, 443} and parsed.username is None and parsed.password is None)


class _SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = _https_url(newurl)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected and not _planet_origin(parsed):
            # Request.remove_header clears both ordinary and unredirected
            # headers on supported Python versions.
            redirected.remove_header("Authorization")
        return redirected


class PlanetClient:
    def __init__(self, api_key: str, before_request=None):
        if not api_key:
            raise ValueError("Set PL_API_KEY in the process environment")
        self.api_key = api_key
        self.opener = build_opener(_SafeRedirect())
        self.before_request = before_request

    def _request(self, request: Request, url: str, *, json_response: bool):
        retryable = request.get_method() in {"GET", "HEAD", "OPTIONS", "TRACE", "PUT", "DELETE"}
        for attempt in range(3):
            try:
                if self.before_request is not None:
                    self.before_request()
                response = self.opener.open(request, timeout=90)
                if json_response:
                    with response:
                        return json.load(response)
                return response
            except HTTPError as exc:
                transient = exc.code == 429 or 500 <= exc.code <= 599
                if retryable and transient and attempt < 2:
                    delay = retry_after_seconds(exc.headers.get("Retry-After"))
                    exc.close()
                    time.sleep(min(120.0, delay if delay is not None else 2 ** attempt))
                    continue
                detail = ""
                try:
                    # JSON API errors are small diagnostic responses. For signed
                    # asset URLs, leave the error body unread so it does not bypass
                    # the Scenes response-body budget.
                    if json_response:
                        error = json.loads(exc.read(16 * 1024))
                        if isinstance(error, dict):
                            selected = {name: error[name] for name in
                                        ("code", "message", "error", "error_hint", "error_hints",
                                         "detail", "field", "general") if name in error}
                            detail = json.dumps(selected, ensure_ascii=False, sort_keys=True)[:800]
                            detail = detail.replace(self.api_key, "[redacted]")
                            detail = re.sub(r"https?://[^\s\"<>]+", "[url]", detail)
                except (OSError, ValueError, TypeError):
                    pass
                finally:
                    exc.close()
                raise PlanetAPIError(exc.code, urlparse(url).path, detail) from exc
            except URLError as exc:
                if retryable and attempt < 2:
                    time.sleep(min(120.0, 2 ** attempt))
                    continue
                raise RuntimeError(f"Planet API connection failed at {urlparse(url).path}: {exc.reason}") from exc
        raise RuntimeError("Planet request retry loop exhausted")

    def json(self, method: str, url: str, body: dict | None = None) -> dict:
        if not _planet_origin(_https_url(url)):
            raise ValueError("Authenticated requests must target https://api.planet.com")
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(url, data=data, method=method, headers={
            "Authorization": "api-key " + self.api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        })
        return self._request(request, url, json_response=True)

    def open_download(self, url: str):
        parsed = _https_url(url)
        headers = {"Authorization": "api-key " + self.api_key} if _planet_origin(parsed) else {}
        return self._request(Request(url, headers=headers), url, json_response=False)


def pages(client: PlanetClient, method: str, url: str, body: dict | None = None):
    seen = set()
    while url:
        if url in seen:
            raise RuntimeError("Repeated API pagination link")
        seen.add(url)
        result = client.json(method, url, body)
        yield result
        url = (result.get("_links") or {}).get("_next")
        method, body = "GET", None


def _item_assets(item: dict) -> set[str]:
    assets = item.get("assets") or []
    return set(assets if isinstance(assets, list) else assets.keys())


def _geometry_bbox(geometry: dict) -> str:
    def pairs(value):
        if value and isinstance(value[0], (int, float)):
            yield value
        else:
            for part in value:
                yield from pairs(part)
    points = list(pairs(geometry["coordinates"]))
    return ",".join(str(value) for value in (
        min(p[0] for p in points), min(p[1] for p in points),
        max(p[0] for p in points), max(p[1] for p in points),
    ))


def catalog(client: PlanetClient, aois: dict[str, dict], windows: list[dict[str, str]], series_id: str | None) -> tuple[list[dict[str, str]], list[dict]]:
    if any(w["source_kind"] == "basemaps" for w in windows) and not series_id:
        raise ValueError("--series-id is required for Basemap windows; list series first")
    if series_id and not all(c.isalnum() or c in "_-" for c in series_id):
        raise ValueError("Invalid series ID")
    rows: dict[tuple[str, str, str, str], dict[str, str]] = {}
    searches = []
    mosaic_pages = None
    quad_hits: dict[tuple[str, str, str], bool] = {}
    for window in windows:
        plot_id = window["plot_id"]
        kind = window["source_kind"]
        start, end = window_bounds(window)
        aoi = aois[plot_id]
        if kind == "scenes":
            query = {
                "item_types": ["PSScene"],
                "geometry": aoi["geometry"],
                "filter": {"type": "DateRangeFilter", "field_name": "acquired", "config": {"gte": start, "lt": end}},
            }
            url = API + "/data/v1/quick-search?_sort=acquired%20asc&_page_size=100"
            results = pages(client, "POST", url, query)
        else:
            query = {"series_id": series_id, "start": start, "end_exclusive": end}
            # Time boundaries are checked locally so mosaics spanning a boundary are retained.
            url = API + f"/basemaps/v1/series/{series_id}/mosaics/"
            if mosaic_pages is None:
                mosaic_pages = list(pages(client, "GET", url))
            results = mosaic_pages
        search = {"window": window, "request": query, "pages": []}
        searches.append(search)
        for page in results:
            search["pages"].append(page)
            items = page.get("features", []) if kind == "scenes" else page.get("mosaics", [])
            for item in items:
                props = item.get("properties") or {}
                if kind == "scenes":
                    acquired = props.get("acquired") or ""
                    if not acquired or not intersects(acquired, acquired, start, end):
                        continue
                    item_id = item["id"]
                    asset_names = _item_assets(item)
                    # New Scenes plans default to the complete SR8 + UDM2 bundle. Keep
                    # broad catalog matches even when the historical item lacks SR8.
                    available = "yes" if {"ortho_analytic_8b_sr", "ortho_udm2"} <= asset_names else "unknown" if not asset_names else "no"
                    permissions = item.get("_permissions") or []
                    required_permissions = {"assets.ortho_analytic_8b_sr:download", "assets.ortho_udm2:download"}
                    permission = "yes" if "assets:download" in permissions or required_permissions <= set(permissions) else "unknown"
                    period_start = period_end = ""
                    cloud = str(props.get("cloud_cover", ""))
                    mosaic_name = ""
                else:
                    period_start, period_end = item.get("first_acquired"), item.get("last_acquired")
                    if not period_start or not period_end:
                        raise ValueError(f"Mosaic {item.get('id')} has no acquisition period")
                    # Mosaic intervals are half-open in the live API (e.g. Jan 1 to Feb 1).
                    if not (parse_utc(period_start) < parse_utc(end) and parse_utc(period_end) > parse_utc(start)):
                        continue
                    interval = str(item.get("interval", ""))
                    normalized_interval = " ".join(interval.lower().split())
                    if interval and normalized_interval not in {"1 mon", "1 month", "1 months", "monthly"}:
                        raise ValueError(f"Mosaic {item.get('id')} has interval {interval!r}; select a monthly series")
                    item_id = str(item["id"])
                    if not all(c.isalnum() or c in "_-" for c in item_id):
                        raise ValueError("Invalid mosaic ID")
                    bbox = _geometry_bbox(aoi["geometry"])
                    quad_key = (aoi["aoi_id"], bbox, item_id)
                    if quad_key not in quad_hits:
                        params = urlencode({"bbox": bbox})
                        quad_url = API + f"/basemaps/v1/mosaics/{item_id}/quads/?{params}"
                        quad_hits[quad_key] = any(quad_page.get("items") for quad_page in pages(client, "GET", quad_url))
                    if not quad_hits[quad_key]:
                        continue
                    mosaic_name = item.get("name", "")
                    acquired, cloud, available, permission = "", "", "unknown", "unknown"
                key = (plot_id, aoi["aoi_id"], kind, item_id)
                if key in rows:
                    existing = rows[key]
                    existing["window_ids"] += ";" + window["window_id"]
                    continue
                candidate_id = hashlib.sha256("|".join(key).encode()).hexdigest()[:16]
                rows[key] = dict(zip(COLUMNS, (
                    candidate_id, window["window_id"], plot_id, aoi["aoi_id"], kind, item_id,
                    mosaic_name, acquired, period_start or "", period_end or "", "intersects_footprint_only",
                    cloud, available, permission, "false", "",
                )))
                if kind == "basemaps":
                    rows[key]["footprint_overlap"] = "quad_bbox_intersects"
    return sorted(rows.values(), key=lambda row: (row["plot_id"], row["source_kind"], row["acquired_utc"] or row["period_start"], row["source_id"])), searches


def selected_candidates(path: Path) -> list[dict[str, str]]:
    rows = read_csv(path)
    if not rows or any(not set(COLUMNS) <= row.keys() for row in rows):
        raise ValueError("candidates.csv is empty or has missing columns")
    invalid = [row["candidate_id"] for row in rows if row["selected"].strip().lower() not in {"true", "false"}]
    if invalid:
        raise ValueError("selected must be true or false: " + ", ".join(invalid))
    return [row for row in rows if row["selected"].strip().lower() == "true"]


def order_request(row: dict[str, str], geometry: dict, bundle: str) -> dict:
    order_key = json.dumps([row["aoi_id"], row["source_kind"], row["source_id"], geometry], sort_keys=True)
    name = "psgrits-" + hashlib.sha256(order_key.encode()).hexdigest()[:16]
    if row["source_kind"] == "basemaps":
        if not row["mosaic_name"]:
            raise ValueError("Basemap candidate is missing mosaic_name")
        return {
            "name": name, "source_type": "basemaps",
            "products": [{"mosaic_name": row["mosaic_name"], "geometry": geometry}],
            "tools": [{"clip": {}}],
        }
    if row["source_kind"] == "scenes":
        return {
            "name": name, "source_type": "scenes",
            "products": [{"item_ids": [row["source_id"]], "item_type": "PSScene", "product_bundle": bundle}],
            "tools": [{"clip": {"aoi": geometry}}],
        }
    raise ValueError("Unknown source_kind")


def request_hash(request: dict) -> str:
    return hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:20]


def _safe_relative(value: str) -> Path:
    parsed = PurePosixPath(value.replace("\\", "/"))
    parts = parsed.parts
    if parsed.is_absolute() or not parts or any(part in {"..", "", "/"} for part in parts) or ":" in parts[0]:
        raise ValueError("Unsafe delivery path")
    return Path(*parts)


def _download(url: str, destination: Path) -> None:
    if urlparse(url).scheme != "https":
        raise ValueError("Only HTTPS delivery links are accepted")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(destination.name + ".part")
    try:
        with urlopen(url, timeout=120) as source, temp.open("wb") as output:
            while chunk := source.read(1024 * 1024):
                output.write(chunk)
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def _valid_file(path: Path, entry: dict) -> bool:
    if not path.is_file() or path.stat().st_size != entry.get("size"):
        return False
    digests = entry.get("digests") or {}
    algorithm = "sha256" if digests.get("sha256") else "md5" if digests.get("md5") else None
    if not algorithm:
        return False
    hasher = hashlib.new(algorithm)
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            hasher.update(chunk)
    return hasher.hexdigest().lower() == digests[algorithm].lower()


def _raster_header(path: Path) -> dict:
    if path.suffix.lower() not in {".tif", ".tiff"}:
        return {}
    try:
        import rasterio
    except ImportError:
        return {"raster_check": "rasterio not installed; file hash checked only"}
    with rasterio.open(path) as source:
        return {
            "crs": str(source.crs), "transform": list(source.transform)[:6],
            "width": source.width, "height": source.height, "count": source.count,
            "dtypes": list(source.dtypes), "nodata": source.nodata,
        }


def _result_file(result: dict, filename: str) -> dict:
    matches = [entry for entry in ((result.get("_links") or {}).get("results") or [])
               if entry.get("name", "").replace("\\", "/").endswith("/" + filename)]
    if len(matches) != 1 or not matches[0].get("location"):
        raise RuntimeError(f"Order result missing or ambiguous: {filename}")
    return matches[0]


def fulfill(client: PlanetClient, request: dict, root: Path, poll_seconds: int, max_wait_seconds: int) -> Path:
    fingerprint = request_hash(request)
    job = root / "requests" / fingerprint
    receipt_path = job / "receipt.json"
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if receipt.get("request_hash") != fingerprint:
            raise RuntimeError("Receipt/request mismatch")
        order_id = receipt.get("order_id")
        if not order_id:
            raise RuntimeError(f"Order submission was interrupted; inspect {job} and Planet order list before retry")
    else:
        write_json(job / "request.json", request)
        write_json(receipt_path, {"request_hash": fingerprint, "order_id": None, "state": "submitting"})
        created = client.json("POST", API + "/compute/ops/orders/v2", request)
        order_id = created["id"]
        write_json(receipt_path, {"request_hash": fingerprint, "order_id": order_id, "state": created.get("state")})
    deadline = time.monotonic() + max_wait_seconds
    while True:
        order = client.json("GET", API + f"/compute/ops/orders/v2/{order_id}")
        state = order.get("state", "unknown")
        write_json(receipt_path, {"request_hash": fingerprint, "order_id": order_id, "state": state})
        if state in {"success", "partial"}:
            break
        if state in {"failed", "cancelled"}:
            raise RuntimeError(f"Order {order_id} ended in state {state}")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Order {order_id} still {state}; rerun download to resume")
        time.sleep(min(poll_seconds, max(0, deadline - time.monotonic())))
    if state == "partial":
        raise RuntimeError(f"Order {order_id} is partial; inspect item omissions before accepting delivery")
    order_dir = root / "downloads" / order_id
    manifest_result = _result_file(order, "manifest.json")
    manifest_path = order_dir / "manifest.json"
    # Signed links can expire. Refreshing the order is safe and does not create a new one.
    _download(manifest_result["location"], manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    inventory = []
    tif_count = 0
    for entry in manifest.get("files", []):
        relative = _safe_relative(entry["path"])
        destination = order_dir / relative
        if not _valid_file(destination, entry):
            result = _result_file(order, relative.as_posix())
            try:
                _download(result["location"], destination)
            except HTTPError as exc:
                if exc.code not in {401, 403}:
                    raise
                order = client.json("GET", API + f"/compute/ops/orders/v2/{order_id}")
                result = _result_file(order, relative.as_posix())
                _download(result["location"], destination)
        if not _valid_file(destination, entry):
            raise RuntimeError(f"File size or checksum mismatch: {relative}")
        header = _raster_header(destination)
        tif_count += destination.suffix.lower() in {".tif", ".tiff"}
        inventory.append({"path": relative.as_posix(), "size": entry["size"], "digests": entry.get("digests"), **header})
    if not tif_count:
        raise RuntimeError(f"Order {order_id} delivered no TIFF; check coverage and usable pixels")
    write_json(job / "raster_inventory.json", inventory)
    write_json(receipt_path, {"request_hash": fingerprint, "order_id": order_id, "state": "verified", "files": len(inventory)})
    return order_dir
