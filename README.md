<p align="center"><img src="assets/logo.svg" width="224" height="189" alt="PS-GRiTS"></p>
<p align="center">
  <strong>PlanetScope 影像的本地时空数据立方体</strong><br>
  <em>按日期对比影像，按坐标提取时序。</em>
</p>
<p align="center"><strong>简体中文</strong> | <a href="README_EN.md" lang="en">English</a></p>
<p align="center">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.12+"></a>
  <a href="#快速开始"><img src="https://img.shields.io/badge/CLI-psgrits-FE7402" alt="psgrits CLI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/Apache--2.0-237C73" alt="Apache-2.0 软件许可"></a>
</p>
<p align="center">
  <a href="#选择产品"><img src="https://img.shields.io/badge/Planet-Basemap%20%2F%20PSScene-042566" alt="Planet Basemap / PSScene"></a>
  <a href="#读取时间序列"><img src="https://img.shields.io/badge/Data-TIFF%20%2B%20Zarr-6B51A3" alt="TIFF + Zarr"></a>
</p>
<p align="center"><a href="#深圳湾的潮滩">深圳湾</a> · <a href="#莫尔格勒河的四季">莫尔格勒河</a> · <a href="#快速开始">安装</a> · <a href="#读取时间序列">读取</a> · <a href="#文档与许可">文档</a></p>

---

🛰️ **[PS-GRiTS](https://github.com/ottoKae/PS-GRiTS)** 属于 [GRiTS Data Cubes](https://github.com/ottoKae#-grits-data-cubes) 系列。看单次拍摄选 [PSScene](#下载-planetscope-逐景影像)，比较月度合成选 [Basemap](#下载-basemap-合成影像)。

🔑 在线检索需要 [Planet 账户](https://www.planet.com/) 和 API key。下载范围与额度取决于账户授权。<br>
📦 先预演再下载，按区域和日期复用本地影像。<br>
🤖 可让 [Coding Agent](#使用-coding-agent) 在本机列出候选日期，确认后再下载。

## 深圳湾的潮滩

**四天之间，河口的水边线移到了哪里？** 这 **12 期**影像选自 2025 年 1 月 4 日至 3 月 24 日。看画面中央，1 月 7 日河道两侧有大片灰褐色滩面，1 月 11 日只剩几小块。

<p align="center">
  <a href="assets/demos/shenzhen_bay_tides.gif"><img src="assets/demos/shenzhen_bay_tides.gif" width="416" alt="深圳湾 12 期近红外假彩色影像。1 月 7 日河口两侧滩面明显，1 月 11 日暗色水面扩大。"></a>
</p>

**近红外假彩色** · 近红外、红光、绿光依次映射到 RGB。植被偏红，水面偏暗。图中可比较水边线位置，无法直接读出潮高。

<details>
<summary>12 期 · 2025 年（月-日，按播放顺序）</summary>

- **01–03** 01-04 · 01-06 · 01-07
- **04–06** 01-09 · 01-11 · 01-12
- **07–08** 02-04 · 02-09
- **09–12** 03-19 · 03-20 · 03-23 · 03-24

</details>

## 莫尔格勒河的四季

**从夏到冬，河曲周围的草地如何变化？** 内蒙古莫尔格勒河的 **15 期**影像都拍于 2025 年。8 月 10 日，河曲在绿草间清晰可见。10 月 25 日草地转为黄褐色，11 月 1 日大片积雪覆盖了河谷。

<p align="center">
  <a href="assets/demos/moergele_seasons.gif"><img src="assets/demos/moergele_seasons.gif" width="416" alt="内蒙古莫尔格勒河 15 期真彩色影像。沿河草地从夏季绿色转为秋季黄褐色，冬季积雪覆盖河谷。"></a>
</p>

**真彩色** · 红、绿、蓝三个可见光波段。动画从 6 月播到 12 月，再回到**同年**的 1 至 4 月。5 月没有入选画面。

<details>
<summary>15 期 · 2025 年（月-日，按播放顺序）</summary>

- **01–04** 06-21 · 07-07 · 08-10 · 09-26
- **05–07** 10-04 · 10-14 · 10-25
- **08–11** 11-01 · 11-07 · 11-20 · 12-24
- **12–15** 01-30 · 02-14 · 03-18 · 04-14

</details>

两组动图均由 [PlanetScope](https://docs.planet.com/data/imagery/planetscope/) 影像制作。帧内时间为北京时间（UTC+8），播放间隔固定，实际观测间隔不等。仓库只提供动图，原始影像需另行获得授权。

## 快速开始

安装需要 **Python 3.12+**。在仓库根目录创建并激活虚拟环境。

<details>
<summary>Windows · PowerShell</summary>

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

</details>

<details>
<summary>Linux / macOS · Bash 或 Zsh</summary>

```sh
python3 -m venv .venv
source .venv/bin/activate
```

</details>

```sh
python -m pip install -e ".[quad,scenes]"
psgrits --help
```

看到子命令列表即安装成功。查看帮助和读取本地归档都无需登录。Windows 用户请尽量选短路径，避免 Zarr 临时文件名过长。

### 配置 Planet 账户

登录 Planet，在 **My Settings** 获取 [API key](https://docs.planet.com/develop/authentication/#obtaining-your-api-key)。下列命令只为当前终端设置 `PL_API_KEY`。请勿将密钥写进配置文件、Git 或聊天消息。

<details>
<summary>Windows · 隐藏输入或读取已配置的用户环境变量</summary>

```powershell
$key = Read-Host 'Planet API key' -AsSecureString
$env:PL_API_KEY = [System.Net.NetworkCredential]::new('', $key).Password
Remove-Variable key
```

如果 Windows 用户环境变量里已有密钥，可直接读取。

```powershell
$env:PL_API_KEY = [Environment]::GetEnvironmentVariable('PL_API_KEY', 'User')
```

</details>

<details>
<summary>Linux / macOS · 隐藏输入</summary>

```sh
printf 'Planet API key: '
read -r -s PL_API_KEY
printf '\n'
export PL_API_KEY
```

</details>

### 准备区域和日期

复制[合成示例](config/example/)到 `config/local/my_area/`，替换为自己的区域与时间。示例用于说明格式，两个案例的实际选区和订单均未公开。

- `download_aois.geojson` 使用 WGS84 经纬度。每个区域有唯一的 `plot_id`，多边形外环闭合且无孔洞。
- PSScene 用 `time_windows_scenes.csv`，Basemap 用 `time_windows.csv`。用 `plot_id` 关联区域，起止日期均计入，按 UTC 检索。
- 可选的 `research_polygon.geojson` 用于下载后检查地块覆盖与质量。

## 选择产品

**按拍摄时间看变化**，用 [PSScene](#下载-planetscope-逐景影像) 下载完整景并保留原始 TIFF。**按合成周期看变化**，用 [Basemap](#下载-basemap-合成影像) 下载与选区相交的完整瓦片（Quad），按原生格网写入 Zarr。两类产品分目录保存，用 SQLite 和 Parquet 索引追溯来源。

<details>
<summary>Visual、SR4、SR8 及真彩色和假彩色的波段组合</summary>

Visual 适合浏览 RGB 影像。需要近红外或定量分析时，选择地表反射率产品（SR）。以下波段编号从 1 开始。

| 产品 | 真彩色 RGB | 假彩色 NIR/R/G |
| --- | --- | --- |
| SR4 | 3/2/1 | 4/3/2 |
| SR8 | 6/4/2 | 8/6/4 |

PSScene 的 `--profile` 可选 `sr4`、`sr8`（默认）或 `visual`。SR4 有蓝、绿、红和近红外。SR8 另有海岸蓝、绿 I、黄和红边。SR 产品随附 UDM2 和 XML，三个选项都保留影像元数据。历史景的波段和权限需逐景确认。

[Basemap](https://docs.planet.com/data/imagery/mosaics/) 的产品与周期由所选系列决定。查询三个月的月度系列，返回匹配的月合成产品。季度合成需选相应系列和 `--cadence quarterly`。单份合成产品可指定 `--mosaic-id`。

</details>

**第一次试用只选一项。** 检索后打开命令返回的 `candidates.csv`，仅将目标行设为 `selected=true`。将 `CANDIDATES.csv` 换成该表的路径，将 `PLAN.json` 和 `PLAN_ID` 换成计划返回的 `plan` 和 `plan_id`。

示例给每份计划设定 16 GiB 累计接收上限、2048 MiB 单文件上限和 10 GiB 磁盘预留量。请按需调整，另行核对 Planet 配额。恢复任务时沿用原计划、输出目录和预算账本。

## 下载 PlanetScope 逐景影像

用 [Data API](https://docs.planet.com/develop/apis/data/) 检索，按采集时间和整景云量初筛。`footprint_overlap` 只表示景与选区相交，地块覆盖率需另查。目录里的资产提示针对 SR8，下载时会按所选产品核对可用性。

```sh
psgrits catalog --aois config/local/my_area/download_aois.geojson --windows config/local/my_area/time_windows_scenes.csv --output local-data/scenes
```

<details>
<summary>选择一景 SR4 并预演 · 不提交订单</summary>

```sh
psgrits scene-plan --candidates "CANDIDATES.csv" --windows config/local/my_area/time_windows_scenes.csv --aois config/local/my_area/download_aois.geojson --output local-data/scenes --profile sr4 --budget-gib 16 --max-asset-mib 2048 --min-free-gib 10
```

填入返回的计划路径。核对 `scene_ids` 与 `scene_count`，预演返回 `executed: false`。

```sh
psgrits scene-fetch --plan "PLAN.json" --output local-data/scenes --max-items 1
```

</details>

<details>
<summary>确认授权后提交订单、下载和校验</summary>

`--execute` 可通过 [Orders API](https://docs.planet.com/develop/apis/orders/) 提交订单并消耗额度。`--max-items 1` 每个新批次最多选一景。重跑会先接续未完成订单，随后可处理下一批。

```sh
psgrits scene-fetch --plan "PLAN.json" --output local-data/scenes --max-items 1 --execute
psgrits scene-status --plan-id "PLAN_ID" --output local-data/scenes
psgrits scene-verify --plan-id "PLAN_ID" --output local-data/scenes --report local-data/scenes/verify.json
```

在 `local-data/scenes/objects/` 查看原件。`verify.json` 中的 `accepted=true` 表示整份计划的文件与索引通过校验。多景计划只取一景时仍可能未完成。地块是否清晰还需结合 UDM2 和 [`scene-audit`](docs/guides/scenes.md) 判断。

</details>

## 下载 Basemap 合成影像

运行 `psgrits series` 查看有权访问的系列。将 `SERIES_ID` 替换为月度系列 ID，再用 [Basemaps API](https://docs.planet.com/develop/apis/basemaps/) 检索瓦片。

```sh
psgrits basemap-catalog --aois config/local/my_area/download_aois.geojson --windows config/local/my_area/time_windows.csv --series-id "SERIES_ID" --cadence monthly --output local-data/basemaps
```

<details>
<summary>选择一个 Quad 并预演 · 不下载影像</summary>

```sh
psgrits basemap-plan --candidates "CANDIDATES.csv" --output local-data/basemaps --budget-gib 16 --max-asset-mib 2048 --min-free-gib 10
```

填入计划路径。核对 `sources` 中的 `mosaic_id`、`quad_id` 和计划总数 `plan_total`，预演返回 `execute: false`。

```sh
psgrits basemap-fetch --plan "PLAN.json" --output local-data/basemaps --max-items 1
```

</details>

<details>
<summary>确认授权后下载、检查入库数量和像元</summary>

`--max-items 1` 指计划的**第一项**，包含已完成项。重跑会复用已有结果，要向后推进需增大这个数。

```sh
psgrits basemap-fetch --plan "PLAN.json" --output local-data/basemaps --max-items 1 --execute
psgrits basemap-status --output local-data/basemaps
psgrits basemap-verify --output local-data/basemaps --report local-data/basemaps/verify.json
```

在 `local-data/basemaps/cubes/` 查看 Zarr。每份观测保留原生波段和有效掩膜，入库后清理临时 TIFF。将 `basemap-status` 中的来源与计划逐项核对，再看 `verify.json` 的 `verified` 和 `corrupt`。有效掩膜不能用来估计云量。

</details>

## 读取时间序列

**同一地点的红光与近红外如何随时间变化？** 用已下载的 PSScene 建立独立的 Zarr。建库会保留原始 TIFF，同一天的多次观测分开存放。精细对比前先用稳定地物检查配准。

<details>
<summary>从本地 PSScene 原件建库 · 无需向 Planet 下单</summary>

完成逐景计划并通过校验后，用该计划的 `PLAN_ID` 生成[格网计划](docs/guides/scene_cube.md)。示例中心在 UTM 17S（EPSG:32717），网格间距 3 米。按实际区域选择投影，派生库的磁盘预算单独计算。

```sh
psgrits scene-cube-plan --source-root local-data/scenes --source-plan-id "PLAN_ID" --output local-data/scene-grid --utm-epsg 32717 --resolution 3 --budget-gib 16 --min-free-gib 10
```

核对切片数量和空间预算。用返回的 `plan` 路径替换 `CUBE_PLAN.json`，在本地写入并校验。

```sh
psgrits scene-cube-build --plan "CUBE_PLAN.json" --source-root local-data/scenes --output local-data/scene-grid --execute
psgrits scene-cube-verify --output local-data/scene-grid --report local-data/scene-grid/verify.json
```

</details>

已有格网库时，先列出入库的切片。

```sh
psgrits scene-cube-status --output local-data/scene-grid
```

在覆盖目标点的 SR4 切片中找到 `cube_product_id` 和 `target_grid_id`，分别替换 `PRODUCT_ID` 和 `GRID_ID`。下例用合成配置中心的经纬度（−81°，−1°），请换成自己格网内的点。

```sh
psgrits scene-cube-point --output local-data/scene-grid --product-id "PRODUCT_ID" --grid-id "GRID_ID" --start 2025-01-01T00:00:00Z --end 2026-01-01T00:00:00Z --x -81 --y -1 --point-crs EPSG:4326 --bands 3 4 --quality-policy clear-only
```

查询覆盖 2025 年，含起点、不含终点。按 `acquired_utc` 和 `observation_ids` 区分每次拍摄。

- `values` 按观测、波段、点位排列。这里两个波段依次是红光和近红外，数值为原始像元值（DN）。分析反射率前按产品元数据换算。
- `clear-only` 只保留有效且明确标为晴空的像元。其余位置返回 `null` 和 `valid=false`，请保留这些缺口。

<details>
<summary>已有 Basemap 归档，如何读取带掩膜的 10 × 10 像元窗口？</summary>

下面取索引中第一条记录的第一个波段。每个 Zarr 存一份观测，数组形状为 `(1, y, x)`。跨期读取需匹配产品、Quad 和格网，详见 [Basemap 读取指南](docs/guides/basemaps.md)。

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

### 使用 Coding Agent

安装 `psgrits`、配置本机认证并允许 Agent 执行本地命令后，可以这样提问。

> 按[下载技能](.agents/skills/ps-grits-stand-downloads/SKILL.md)，只检索 `config/local/my_area/` 中的 PSScene 时间窗。按日期列出候选景、相交标志和整景云量，标出未知项，给出候选表路径。不要下单或下载。

## 文档与许可

- [存储结构与旧版月度库](docs/README.md) · [Basemap](docs/guides/basemaps.md) · [PSScene](docs/guides/scenes.md) · [格网与读取](docs/guides/scene_cube.md)
- [配色与几何对齐](docs/guides/visualization.md) · [选区与动画工作流](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md)。案例通过项目脚本制作，目前没有通用 GUI 启动命令。
- [源码版本 0.1.0](pyproject.toml) · [测试与发布范围](docs/development/publication.md) · [Apache-2.0 软件许可](LICENSE)。影像的使用与再分发遵循 Planet 授权。

<details>
<summary>离线测试</summary>

```sh
python -m unittest discover -s tests -v
python tooling/check_pipeline.py
```

</details>
