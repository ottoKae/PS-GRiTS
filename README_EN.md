<p align="center"><img src="assets/logo.svg" width="224" height="189" alt="PS-GRiTS"></p>
<p align="center">
  <strong>A local PlanetScope data cube</strong><br>
  <em>Track a pixel across acquisition dates.</em>
</p>
<p align="center"><a href="README.md" lang="zh-CN">简体中文</a> | <strong>English</strong></p>
<p align="center">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.12+"></a>
  <a href="#quick-start"><img src="https://img.shields.io/badge/CLI-psgrits-FE7402" alt="psgrits CLI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/Apache--2.0-237C73" alt="Apache-2.0 software license"></a>
</p>
<p align="center">
  <a href="#choose-a-product"><img src="https://img.shields.io/badge/Planet-Basemap%20%2F%20PSScene-042566" alt="Planet Basemap / PSScene"></a>
  <a href="#read-a-time-series"><img src="https://img.shields.io/badge/Data-TIFF%20%2B%20Zarr-6B51A3" alt="TIFF + Zarr"></a>
</p>
<p align="center"><a href="#tidal-flats-in-shenzhen-bay">Bay</a> · <a href="#the-moergele-river-in-2025">Grasslands</a> · <a href="#quick-start">Setup</a> · <a href="#read-a-time-series">Read</a> · <a href="#documentation-and-licensing">Docs</a></p>

---

🛰️ **[PS-GRiTS](https://github.com/ottoKae/PS-GRiTS)** is part of [GRiTS Data Cubes](https://github.com/ottoKae#-grits-data-cubes). Use [PSScene](#download-planetscope-scenes) for individual acquisitions or [Basemap](#download-basemap-mosaics) for monthly mosaics.

🔑 Search with a [Planet account](https://www.planet.com/) and API key. Access and quota depend on your account.<br>
📦 Preview downloads, then reuse local imagery by area and date.<br>
🤖 A [coding agent](#using-a-coding-agent) can list dates locally and wait for your approval to download.

## Tidal flats in Shenzhen Bay

**How does the waterline shift in four days?** These **12 selected observations** span 4 January to 24 March 2025. Look at the river mouth near the centre. Broad grey-brown flats flank the channel on 7 January. By 11 January only small patches are visible.

<p align="center">
  <a href="assets/demos/shenzhen_bay_tides.gif"><img src="assets/demos/shenzhen_bay_tides.gif" width="416" alt="Twelve false-colour views of Shenzhen Bay. The flats visible on 7 January lie mostly under dark water on 11 January."></a>
</p>

**Near-infrared false colour** · Near-infrared, red and green map to RGB. Vegetation appears red and water looks dark. The images show the position of the waterline. Measuring tide height requires additional data.

<details>
<summary>12 dates · 2025 (MM-DD) in loop order</summary>

- **01–03** 01-04 · 01-06 · 01-07
- **04–06** 01-09 · 01-11 · 01-12
- **07–08** 02-04 · 02-09
- **09–12** 03-19 · 03-20 · 03-23 · 03-24

</details>

## The Moergele River in 2025

**How does the grassland change around the same river bends?** These **15 views** show the same stretch of the river in Inner Mongolia. On 10 August the river winds through green grass. By 25 October the grass is brown. On 1 November snow covers much of the valley.

<p align="center">
  <a href="assets/demos/moergele_seasons.gif"><img src="assets/demos/moergele_seasons.gif" width="416" alt="Fifteen natural-colour views of the Moergele River in Inner Mongolia, from green summer grass to brown autumn hills and snow."></a>
</p>

**Natural colour** · The image uses the red, green and blue bands. The loop runs from June to December, then returns to January through April of the **same year**. No May scene was selected.

<details>
<summary>15 dates · 2025 (MM-DD) in loop order</summary>

- **01–04** 06-21 · 07-07 · 08-10 · 09-26
- **05–07** 10-04 · 10-14 · 10-25
- **08–11** 11-01 · 11-07 · 11-20 · 12-24
- **12–15** 01-30 · 02-14 · 03-18 · 04-14

</details>

Both animations use selected [PlanetScope](https://docs.planet.com/data/imagery/planetscope/) images. Frame labels show Beijing time (UTC+8). Frames play at a constant rate even though acquisitions are unevenly spaced. Only the previews are included here. Access to the source imagery requires separate permission.

## Quick start

Use **Python 3.12+**. Create and activate a virtual environment from the repository root.

<details>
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

```sh
python -m pip install -e ".[quad,scenes]"
psgrits --help
```

A list of subcommands confirms the installation. Help and local reads work offline. On Windows, choose short paths to leave room for temporary Zarr filenames.

### Connect your Planet account

Sign in to Planet and get your [API key](https://docs.planet.com/develop/authentication/#obtaining-your-api-key) under **My Settings**. The commands below set `PL_API_KEY` in the current shell only. Keep the key out of configuration files, Git and chat.

<details>
<summary>Windows · Enter the key privately or load an existing user variable</summary>

```powershell
$key = Read-Host 'Planet API key' -AsSecureString
$env:PL_API_KEY = [System.Net.NetworkCredential]::new('', $key).Password
Remove-Variable key
```

If you have already set a Windows user variable, load it instead.

```powershell
$env:PL_API_KEY = [Environment]::GetEnvironmentVariable('PL_API_KEY', 'User')
```

</details>

<details>
<summary>Linux / macOS · Enter the key without echoing it</summary>

```sh
printf 'Planet API key: '
read -r -s PL_API_KEY
printf '\n'
export PL_API_KEY
```

</details>

### Prepare your area and dates

Copy the [synthetic templates](config/example/) to `config/local/my_area/` and replace the area and dates. The examples illustrate the input format. The actual study boundaries and orders for the animations are private.

- In `download_aois.geojson`, use WGS84 longitude and latitude, a unique `plot_id` for each area and closed polygon rings without holes.
- Use `time_windows_scenes.csv` for PSScene or `time_windows.csv` for Basemap. Match each window by `plot_id`. Searches include both dates in UTC.
- Optionally supply `research_polygon.geojson` to check local coverage and quality after download.

## Choose a product

[PSScene](#download-planetscope-scenes) preserves acquisition times and the original full-scene TIFFs. [Basemap](#download-basemap-mosaics) stores complete tiles (Quads) that intersect the area of interest as native-grid Zarr observations. Keep them in separate directories. SQLite and Parquet indexes track the sources.

<details>
<summary>Visual, SR4, SR8 and band combinations</summary>

Choose Visual for RGB previews. Use surface reflectance (SR) for near-infrared imagery or quantitative analysis. Band numbers start at 1.

| Product | RGB | NIR/red/green |
| --- | --- | --- |
| SR4 | 3/2/1 | 4/3/2 |
| SR8 | 6/4/2 | 8/6/4 |

PSScene accepts `--profile sr4`, `sr8` (default) or `visual`. SR4 contains blue, green, red and near-infrared. SR8 adds coastal blue, green I, yellow and red edge. The SR profiles include UDM2 masks and XML. All three keep scene metadata. Check band availability and access for each historical scene.

For [Basemap](https://docs.planet.com/data/imagery/mosaics/), the series sets the product and cadence. A three-month search on a monthly series returns matching monthly mosaics. For quarterly imagery choose a quarterly series and `--cadence quarterly`. Use `--mosaic-id` for a single mosaic.

</details>

**Start with one item.** After a search, open the reported `candidates.csv` and set `selected=true` only on the row you want. Replace `CANDIDATES.csv` with that file path. After planning, substitute the returned `plan` and `plan_id` for `PLAN.json` and `PLAN_ID`.

The examples cap incoming data per plan at 16 GiB and individual files at 2048 MiB, reserving 10 GiB of free disk space. Adjust these limits and check your Planet quota separately. Resume with the same plan, output directory and budget ledger.

## Download PlanetScope scenes

Search the [Data API](https://docs.planet.com/develop/apis/data/) by area and time. Screen by acquisition time and scene cloud cover. `footprint_overlap` indicates an intersection only. Check actual coverage separately. Asset hints refer to SR8. The download step checks your selected product.

```sh
psgrits catalog --aois config/local/my_area/download_aois.geojson --windows config/local/my_area/time_windows_scenes.csv --output local-data/scenes
```

<details>
<summary>Plan and preview one SR4 scene without placing an order</summary>

```sh
psgrits scene-plan --candidates "CANDIDATES.csv" --windows config/local/my_area/time_windows_scenes.csv --aois config/local/my_area/download_aois.geojson --output local-data/scenes --profile sr4 --budget-gib 16 --max-asset-mib 2048 --min-free-gib 10
```

Insert the plan path and check `scene_ids` and `scene_count`. The preview returns `executed: false`.

```sh
psgrits scene-fetch --plan "PLAN.json" --output local-data/scenes --max-items 1
```

</details>

<details>
<summary>After approval, order, download and verify</summary>

`--execute` can submit an order through the [Orders API](https://docs.planet.com/develop/apis/orders/) and consume quota. `--max-items 1` selects at most one scene per new batch. Rerunning resumes an unfinished order first, then later runs can fetch the next batch.

```sh
psgrits scene-fetch --plan "PLAN.json" --output local-data/scenes --max-items 1 --execute
psgrits scene-status --plan-id "PLAN_ID" --output local-data/scenes
psgrits scene-verify --plan-id "PLAN_ID" --output local-data/scenes --report local-data/scenes/verify.json
```

Find originals under `local-data/scenes/objects/`. In `verify.json`, `accepted=true` means the files and index passed checks for the whole plan. A single batch may leave a larger plan incomplete. Check local conditions using UDM2 and [`scene-audit`](docs/guides/scenes.md).

</details>

## Download Basemap mosaics

Run `psgrits series` to list accessible series. Replace `SERIES_ID` with a monthly series ID and search for Quads with the [Basemaps API](https://docs.planet.com/develop/apis/basemaps/).

```sh
psgrits basemap-catalog --aois config/local/my_area/download_aois.geojson --windows config/local/my_area/time_windows.csv --series-id "SERIES_ID" --cadence monthly --output local-data/basemaps
```

<details>
<summary>Plan and preview one Quad without downloading imagery</summary>

```sh
psgrits basemap-plan --candidates "CANDIDATES.csv" --output local-data/basemaps --budget-gib 16 --max-asset-mib 2048 --min-free-gib 10
```

Insert the returned plan path. Check `mosaic_id` and `quad_id` under `sources` and the count in `plan_total`. The preview returns `execute: false`.

```sh
psgrits basemap-fetch --plan "PLAN.json" --output local-data/basemaps --max-items 1
```

</details>

<details>
<summary>After approval, download and check the archive and pixels</summary>

`--max-items 1` selects the **first entry in the plan**, even if it has already been archived. Rerunning reuses it. Increase the limit to advance.

```sh
psgrits basemap-fetch --plan "PLAN.json" --output local-data/basemaps --max-items 1 --execute
psgrits basemap-status --output local-data/basemaps
psgrits basemap-verify --output local-data/basemaps --report local-data/basemaps/verify.json
```

Find Zarr stores under `local-data/basemaps/cubes/`. Each observation retains native bands and validity masks. The temporary TIFF is removed after ingestion. Compare the sources in `basemap-status` with your plan, then inspect `verified` and `corrupt` in `verify.json`. Validity masks do not measure cloud cover.

</details>

## Read a time series

**How do red and near-infrared values change at one location?** Build a separate Zarr cube from your archived PSScene files. Keep the original TIFFs and each same-day observation. Check alignment on stable features before making fine-scale comparisons.

<details>
<summary>Build a cube from local PSScene files without placing an order</summary>

After the entire PSScene plan passes verification, use its `PLAN_ID` in a [grid plan](docs/guides/scene_cube.md). The synthetic area lies in UTM zone 17S (EPSG:32717). This example uses a 3 m grid. Choose a projection for your area and budget separately for local storage.

```sh
psgrits scene-cube-plan --source-root local-data/scenes --source-plan-id "PLAN_ID" --output local-data/scene-grid --utm-epsg 32717 --resolution 3 --budget-gib 16 --min-free-gib 10
```

Check the slice count and storage budget. Replace `CUBE_PLAN.json` with the returned `plan` path, then build and verify locally.

```sh
psgrits scene-cube-build --plan "CUBE_PLAN.json" --source-root local-data/scenes --output local-data/scene-grid --execute
psgrits scene-cube-verify --output local-data/scene-grid --report local-data/scene-grid/verify.json
```

</details>

List the archived slices.

```sh
psgrits scene-cube-status --output local-data/scene-grid
```

Choose an SR4 slice covering your point. Substitute its `cube_product_id` and `target_grid_id` for `PRODUCT_ID` and `GRID_ID`. The example uses the centre of the synthetic template (−81°, −1°). Replace it with a longitude and latitude inside your grid.

```sh
psgrits scene-cube-point --output local-data/scene-grid --product-id "PRODUCT_ID" --grid-id "GRID_ID" --start 2025-01-01T00:00:00Z --end 2026-01-01T00:00:00Z --x -81 --y -1 --point-crs EPSG:4326 --bands 3 4 --quality-policy clear-only
```

The query covers 2025, including the start and excluding the end of the interval. Use `acquired_utc` and `observation_ids` to identify each acquisition.

- `values` has axes for observation, band and point. The bands here are red and near-infrared, in that order. Convert the raw digital numbers (DN) using the product metadata before interpreting reflectance.
- `clear-only` retains valid pixels classified as clear. Keep the gaps marked by `null` and `valid=false`.

<details>
<summary>Read a masked 10 × 10 pixel window from a Basemap archive</summary>

This reads the first band of the first indexed record. Each Zarr store contains one observation with arrays shaped `(1, y, x)`. Match the product, Quad and grid across dates as described in the [Basemap guide](docs/guides/basemaps.md).

```python
from pathlib import Path
import zarr
from psgrits.basemap_archive import records

root = Path("local-data/basemaps")
row = records(root)[0]
group = zarr.open_group(str(root / row["store_path"]), mode="r")
window = (0, slice(0, 10), slice(0, 10))
values = group["image/band_1"][window]
valid = group["image/mask_1"][window] > 0
print(row["mosaic_id"], row["quad_id"], values[valid])
```

</details>

### Using a coding agent

Install `psgrits`, configure local credentials and allow the agent to run local commands. For a search only, try this prompt.

> Follow the [download skill](.agents/skills/ps-grits-stand-downloads/SKILL.md) and search the PSScene windows in `config/local/my_area/`. List candidate scenes by date with intersection flags and scene cloud cover. Flag unknown values and give me the path to the candidate table. Do not order or download imagery.

## Documentation and licensing

- [Storage and legacy monthly archives](docs/README.md) · [Basemap](docs/guides/basemaps.md) · [PSScene](docs/guides/scenes.md) · [Grid and reader](docs/guides/scene_cube.md)
- [Colour and alignment](docs/guides/visualization.md) · [ROI and animation workflow](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md). The examples use project scripts. There is no general GUI launcher.
- [Source version 0.1.0](pyproject.toml) · [Testing and publication](docs/development/publication.md) · [Apache-2.0 software license](LICENSE). Planet's terms govern imagery use and redistribution.

<details>
<summary>Offline tests</summary>

```sh
python -m unittest discover -s tests -v
python tooling/check_pipeline.py
```

</details>
