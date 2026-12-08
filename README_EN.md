<p align="center">
  <img src="assets/logo.svg" width="224" height="189" alt="PS-GRiTS logo: an orange satellite orbit around a Basemap grid and stacked PSScene imagery">
</p>

<p align="right"><a href="README.md">简体中文</a> | <a href="README_EN.md">English</a></p>

<p align="center">
  <em>Retrieve Planet imagery by area and date, and build reusable optical time series.</em>
  <br>
  <em>Connect composite basemaps and multispectral scenes for downloading, analysis, and change visualization.</em>
</p>

<p align="center">
  <a href="#installation"><img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.12 or later"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.1.0-orange" alt="Source version 0.1.0"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-green" alt="Apache 2.0 code license"></a>
</p>
<p align="center">
  <a href="#download-basemap-mosaics"><img src="https://img.shields.io/badge/Basemap-mosaics-3776AB" alt="Basemap composite imagery"></a>
  <a href="#download-planetscope-scenes"><img src="https://img.shields.io/badge/PSScene-multispectral-FE7402" alt="PSScene multispectral imagery"></a>
</p>

---

<table>
  <tr>
    <th width="50%">Shenzhen Bay · Tidal-flat change</th>
    <th width="50%">Inner Mongolia · Seasonal grassland change</th>
  </tr>
  <tr>
    <td align="center"><img src="assets/demos/shenzhen_bay_tides.gif" width="320" alt="Water and tidal flats in Shenzhen Bay across dates, shown in near-infrared false color"></td>
    <td align="center"><img src="assets/demos/moergele_seasons.gif" width="320" alt="Grassland in Inner Mongolia changing from green to yellow and snow-covered, shown in natural color"></td>
  </tr>
  <tr>
    <td align="center">12 dates · near-infrared false color</td>
    <td align="center">15 dates · natural color</td>
  </tr>
</table>

*Imagery: PlanetScope. These selected observations are from different dates; each frame shows its date. Open the [Shenzhen Bay GIF](assets/demos/shenzhen_bay_tides.gif) or [grassland GIF](assets/demos/moergele_seasons.gif).*

## What data can I download?

| Product | Temporal coverage | Bands | Typical use | Selection in the tool |
| --- | --- | --- | --- | --- |
| **Basemap Visual** | Weekly, biweekly, monthly, quarterly, and other composite products | RGB, usually with an alpha band | Map viewing, landscape change, and visual interpretation | Select a series with `basemap-catalog` |
| **Basemap SR4** | Depends on the selected series | Blue, green, red, near-infrared | True/false-color composites and vegetation analysis | Select a four-band surface-reflectance series |
| **Basemap SR8** | Depends on the selected series | 8 multispectral bands | Multispectral analysis, including red-edge bands | Select an eight-band surface-reflectance series |
| **PSScene SR4** | Individual acquisitions with acquisition times | Blue, green, red, near-infrared | Tracking harvest, land clearing, tides, and other events | `scene-plan --profile sr4` |
| **PSScene SR8** | Individual acquisitions with acquisition times | 8 multispectral bands | Per-scene multispectral analysis | `scene-plan --profile sr8` (default) |
| **PSScene Visual** | Individual acquisitions with acquisition times | RGB | Direct viewing in natural color | `scene-plan --profile visual` |

**Choosing a product:** Use Basemap Visual for composite landscape views, SR4 for RGB plus near-infrared, and PSScene when acquisition dates matter. Visual products are color images for display and do not contain near-infrared. SR products are surface-reflectance data and can be used for quantitative analysis.

<details>
<summary>Bands, cadence, and access</summary>

- **Bands and companion files:** The eight bands are coastal blue, blue, green I, green, yellow, red, red edge, and near-infrared. PSScene SR4/SR8 downloads include UDM2 quality masks, XML, and image metadata. Visual downloads include imagery and metadata.
- **Composite cadence:** Basemap cadence is determined by the provider's product. Querying three months from a monthly series returns three monthly images; it does not create a quarterly composite. A standalone composite can also be selected by Mosaic ID.
- **Account access:** Available products, dates, areas, and download quotas depend on account permissions. Historical imagery may not be available in an eight-band version. See the official [PlanetScope](https://docs.planet.com/data/imagery/planetscope/) and [Basemap / Mosaics](https://docs.planet.com/data/imagery/mosaics/) documentation.

</details>

## Where to start

- **First time here:** Review [product selection](#what-data-can-i-download), [API key setup](#create-an-account-and-configure-an-api-key), [installation](#installation), and [area and date inputs](#prepare-your-area-and-dates).
- **Monthly or quarterly composites:** Follow [the Basemap workflow](#download-basemap-mosaics).
- **Multispectral imagery from specific dates:** Follow [the PSScene workflow](#download-planetscope-scenes).
- **Already have imagery:** See [data storage, reading, and visualization](#data-storage-reading-and-visualization).
- **Using a Coding Agent:** Start with [the task examples](#using-a-coding-agent).

## Installation

Python **3.12 or later** is required. Create and activate a virtual environment from the repository root:

<details open>
<summary>Windows · PowerShell</summary>

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

</details>

<details>
<summary>Linux / macOS · Bash or Zsh</summary>

```sh
python3 -m venv .venv
source .venv/bin/activate
```

</details>

After activation, use the same commands on all platforms:

```sh
python -m pip install -e ".[quad,scenes]"
psgrits --help
```

After [configuring your API key](#create-an-account-and-configure-an-api-key), run `psgrits series` to list Basemap series available to your account.

## Create an account and configure an API key

You need a **Planet account** with access to the imagery products you want to use. Sign in at [Planet](https://www.planet.com/), then get an API key from **My Settings** (see [Planet's authentication guide](https://docs.planet.com/develop/authentication/#obtaining-your-api-key)). Creating an account alone does not grant access to every imagery product.

<details open>
<summary>Windows · Enter and save an API key</summary>

```powershell
$secureKey = Read-Host 'Planet API key' -AsSecureString
$env:PL_API_KEY = [System.Net.NetworkCredential]::new('', $secureKey).Password
[Environment]::SetEnvironmentVariable('PL_API_KEY', $env:PL_API_KEY, 'User')
Remove-Variable secureKey
```

If a future IDE terminal does not see the saved key, run:

```powershell
$env:PL_API_KEY = [Environment]::GetEnvironmentVariable('PL_API_KEY', 'User')
```

</details>

<details>
<summary>Linux / macOS · Set the key for the current terminal</summary>

```sh
export PL_API_KEY="YOUR_API_KEY"
```

</details>

Keep the key in your local environment. Do not put it in code or commit it to Git. PS-GRiTS handles API authentication and download requests.

## Prepare your area and dates

Copy the [example configuration](config/example) to a task directory such as `config/local/my_area/`, then edit the area and dates:

| File | Contents |
| --- | --- |
| `download_aois.geojson` | Area boundaries in WGS84 coordinates; each feature has a unique `plot_id` |
| `time_windows.csv` | Basemap query dates; `source_kind` is `basemaps` |
| `time_windows_scenes.csv` | PSScene query dates; `source_kind` is `scenes` |
| `research_polygon.geojson` | Optional; used for post-download plot coverage and local cloud statistics |

Example time-window CSV with start and end dates:

```csv
window_id,plot_id,source_kind,start_date,end_date
site01-2025,site01,scenes,2025-01-01,2025-12-31
```

The `plot_id` values must match between the CSV and GeoJSON. One configuration can contain multiple areas or time windows.

The Basemap workflow downloads complete **Quads** (imagery tiles) that intersect the area. The PSScene workflow downloads complete scenes. To select an ROI in a web quicklook and download a clipped area, see the [ROI and visualization workflow](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md).

## Download Basemap mosaics

The following commands work in PowerShell, Bash, and Zsh. Replace the uppercase placeholders with the paths or IDs returned by the previous step. For monthly imagery, first run `psgrits series` to get a `SERIES_ID`, then search:

```sh
psgrits basemap-catalog --aois config/local/my_area/download_aois.geojson --windows config/local/my_area/time_windows.csv --series-id "SERIES_ID" --cadence monthly --output local-data/basemaps
```

Open the generated `candidates.csv` and set `selected=true` for the rows to download. To select every matching image, add `--select-all` during catalog search. For quarterly products, use `--cadence quarterly`. A standalone composite can be specified with `--mosaic-id`.

Create a download plan:

```sh
psgrits basemap-plan --candidates "CANDIDATES.csv" --output local-data/basemaps --budget-gib 16 --max-asset-mib 2048 --min-free-gib 10
```

Preview the first item, download it, then verify the archive:

```sh
psgrits basemap-fetch --plan "PLAN.json" --output local-data/basemaps --max-items 1
psgrits basemap-fetch --plan "PLAN.json" --output local-data/basemaps --max-items 1 --execute
psgrits basemap-status --output local-data/basemaps
psgrits basemap-verify --output local-data/basemaps --report local-data/basemaps/verify.json
```

The capacity options limit local downloads and reserve disk space. They are independent of the Planet account's area quota.

> **For Basemap, `--max-items N` means the first N entries in the plan, including completed entries.** Increase N to continue. Repeating the same command reuses completed entries; if omitted, the command processes the first 16 entries by default.

## Download PlanetScope scenes

The example below uses **SR4 (RGB + near-infrared)**. First search for candidate scenes:

```sh
psgrits catalog --aois config/local/my_area/download_aois.geojson --windows config/local/my_area/time_windows_scenes.csv --output local-data/scenes
```

Review the candidate table by date, coverage, and cloud amount, then set `selected=true` for the rows you want. Create a plan:

```sh
psgrits scene-plan --candidates "CANDIDATES.csv" --windows config/local/my_area/time_windows_scenes.csv --aois config/local/my_area/download_aois.geojson --output local-data/scenes --profile sr4 --budget-gib 16 --max-asset-mib 2048 --min-free-gib 10
```

Preview, download, and verify. For eight-band data or a natural-color product, change `--profile sr4` to `sr8` or `visual`:

```sh
psgrits scene-fetch --plan "PLAN.json" --output local-data/scenes --max-items 2
psgrits scene-fetch --plan "PLAN.json" --output local-data/scenes --max-items 2 --execute
psgrits scene-status --plan-id "PLAN_ID" --output local-data/scenes
psgrits scene-verify --plan-id "PLAN_ID" --output local-data/scenes --report local-data/scenes/verify.json
```

> **For PSScene, `--max-items N` means up to N scenes per batch.** Repeating the command resumes an unfinished batch or downloads the next batch. This differs from Basemap's “first N plan entries” behavior.

Scene-level cloud cover is useful for an initial screen. Check local imagery or UDM2 to determine whether the target plot is actually clear. Candidate asset hints are generated for SR8; actual asset availability for SR4 or Visual is checked during download according to the selected product.

## Data storage, reading, and visualization

Basemap and PSScene data are stored in separate output directories:

| Data | Local format | How to read it |
| --- | --- | --- |
| Basemap | Native-grid Zarr, source metadata, SQLite and Parquet indexes | Read pixels, spatial windows, or time series with Python |
| PSScene | Original TIFFs, product-provided UDM2/XML, JSON metadata, and indexes | QGIS, Rasterio, or another GeoTIFF tool |
| Optional PSScene gridded time series | A common-grid Zarr and index derived from downloaded TIFFs | Point time series and batch spatial reads |

**The new Basemap archive preserves native pixels, bands, and masks; intermediate TIFFs are not retained after ingestion.** Original PSScene TIFFs are retained. To create a common-grid derivative, see the [Scenes gridded workflow](docs/guides/scene_cube.md).

After downloading Basemap data, open the first observation with Python and read a 10 × 10 pixel window:

```python
import zarr
from psgrits.basemap_archive import records
root = "local-data/basemaps"
group = zarr.open_group(f"{root}/{records(root)[0]['store_path']}", mode="r")
print(group["image"]["band_1"][0, 100:110, 100:110])
```

This reads the original values for band 1. Its valid-data mask is `image/mask_1`. See the [Basemap reading API](docs/guides/basemaps.md) for multi-date access.

Common multispectral band combinations are shown below. Band numbers start at 1:

| Product | True color R/G/B | Near-infrared false color NIR/R/G |
| --- | --- | --- |
| SR4 | 3/2/1 | 4/3/2 |
| SR8 | 6/4/2 | 8/6/4 |

SR quicklooks require display-range and brightness settings. These affect previews only, not the scientific data. Visual products can use their supplied colors directly. Keep display settings and spatial extent consistent for time-series comparisons.

The [ROI and visualization workflow](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md) covers web quicklook selection, clipped downloads, geometric alignment, true/false-color PNGs, comparison presentations, large GIFs, and WeChat-sized GIFs. It currently runs through project scripts and does not have a standalone GUI launch command.

## Using a Coding Agent

You can give an Agent an area, date range, and product request directly. For example:

> Read `.agents/skills/ps-grits-stand-downloads/SKILL.md`. Use the area and dates in `config/local/my_area/` to search for four-band PSScene surface-reflectance imagery. First list candidate dates, coverage, and cloud amounts. Then download the selected scenes to `local-data/scenes/` and report their file locations and completion status.

For web ROI selection, true/false-color comparisons, presentations, or GIFs, use the [ROI and visualization skill](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md). The Agent uses the same download and reading tools; the API key remains in the local environment.

## More documentation

<details>
<summary>Which Planet APIs does the tool use?</summary>

| API | Purpose | Related operation |
| --- | --- | --- |
| [Basemaps API](https://docs.planet.com/develop/apis/basemaps/) | Query series, mosaics, and Quads; download composite imagery | `series`, `basemap-*` |
| [Data API](https://docs.planet.com/develop/apis/data/) | Search scenes by area and date | `catalog` |
| [Orders API](https://docs.planet.com/develop/apis/orders/) | Submit scene orders and retrieve delivered files | `scene-fetch --execute` |

</details>

| Topic | Documentation |
| --- | --- |
| Basemap products, archive structure, and Python reading | [Basemap products and cadences](docs/guides/basemaps.md) (Chinese) |
| Scene TIFFs, indexes, and downloads | [Scenes download and archive](docs/guides/scenes.md) (Chinese) |
| Building a gridded archive and reading points/windows | [Scenes gridded workflow](docs/guides/scene_cube.md) (Chinese) |
| Existing data structures and legacy monthly archive | [Data storage and capabilities](docs/README.md) (Chinese) |
| Web ROI selection, display settings, and animated deliverables | [Visualization workflow](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md) (Chinese) |
| Catalog search and batch downloads with an AI Agent | [Download skill](.agents/skills/ps-grits-stand-downloads/SKILL.md) (Chinese) |
| Tests and publication scope | [Publication guide](docs/development/publication.md) (Chinese) |

Tests and local checks:

```sh
python -m unittest discover -s tests -v
python tooling/check_pipeline.py
```

<details>
<summary>Logo legend</summary>

The tiled grid represents Basemap, stacked imagery represents PSScene, and the orange orbit represents satellite observations.

</details>
