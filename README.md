<p align="center"><img src="assets/logo.svg" width="224" height="189" alt="PS-GRiTS"></p>
<p align="center">
  <strong>PlanetScope 影像的本地时空数据立方体</strong><br>
  <em>按日期对比影像，按坐标提取时序。</em>
</p>
<p align="center"><strong>简体中文</strong> | <a href="README_EN.md" lang="en">English</a></p>
<p align="center">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.12+"></a>
  <a href="#快速开始"><img src="https://img.shields.io/badge/CLI-psgrits-FE7402" alt="psgrits CLI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GRiTS%20NC%201.0-226476" alt="GRiTS 非商业软件许可 1.0"></a>
</p>
<p align="center">
  <a href="#选择产品"><img src="https://img.shields.io/badge/Planet-Basemap%20%2F%20PSScene-042566" alt="Planet Basemap / PSScene"></a>
  <a href="#读取时间序列"><img src="https://img.shields.io/badge/Data-TIFF%20%2B%20Zarr-6B51A3" alt="TIFF + Zarr"></a>
</p>
<p align="center"><a href="#选择产品">产品选择</a> · <a href="#波段顺序">波段顺序</a> · <a href="#quad-格网">Quad 格网</a><br>
  <a href="#深圳湾的潮滩">深圳湾</a> · <a href="#莫尔格勒河的四季">莫尔格勒河</a> · <a href="#快速开始">安装</a> · <a href="#读取时间序列">读取</a> · <a href="#文档与许可">文档</a></p>

---

🛰️ **[PS-GRiTS](https://github.com/ottoKae/PS-GRiTS)** 属于 [GRiTS Data Cubes](https://github.com/ottoKae/GRiTS_Data_Cubes_Agent/blob/main/README.zh-CN.md) 系列。看单次拍摄选 [PSScene](#下载-planetscope-逐景影像)，比较多期合成选 [Basemap](#下载-basemap-合成影像)。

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

## 选择产品

要追踪深圳湾水边线这样几天内就能看到的变化，选 **[PSScene](#下载-planetscope-逐景影像)**。每景 3 米分辨率的 PlanetScope 影像都保留拍摄时间。要逐月比较同一片区域，选 **[Basemap](#下载-basemap-合成影像)**。同一期合成图中的像元可能来自不同日期。

| 产品 | 适用场景 |
| --- | --- |
| **PSScene Visual** | 查看某次拍摄的真彩色影像。 |
| **PSScene SR4** | 逐景追踪水边线或计算 NDVI。 |
| **PSScene SR8** | 提取特定日期的红边反射率。 |
| **Basemap Visual** | 用真彩色合成图对比不同时期的地貌。 |
| **Basemap SR4** | 用每期合成图的红光与近红外波段分析植被。 |
| **Basemap SR8** | 结合红边和黄光等波段，比较多期合成影像。 |

- **PSScene** · `scene-plan --profile` 可选 `visual`、`sr4` 或 `sr8`（默认）。三者都保留整景 TIFF 和影像元数据。SR 产品还包含 UDM2 质量掩膜和 XML 元数据。
- **Basemap** · 用 `psgrits series` 查找周、双周、月或季度系列。用 `basemap-catalog --series-id` 指定系列，或用 `--mosaic-id` 指定单期合成图。查询月度系列的三个月，得到的仍是各月合成图。需要季度合成时，选择季度系列并指定 `--cadence quarterly`。

制定计划前，先核对账户权限和历史覆盖范围。两类产品分目录保存，用 SQLite 和 Parquet 索引追溯每次观测的来源。

### 波段顺序

**Visual** 提供显示用的真彩色 RGB。**SR4** 和 **SR8** 分别提供 4 个和 8 个地表反射率波段，均包含近红外（NIR）。[PlanetScope 波段编号](https://docs.planet.com/data/imagery/planetscope/#band-order)从 1 开始。下表只列光谱波段，部分影像还带有表示透明度的 Alpha 通道。

| 波段 | Visual | SR4 | SR8 |
| --- | --- | --- | --- |
| 1 | 红光 | 蓝光 | 海岸蓝 |
| 2 | 绿光 | 绿光 | 蓝光 |
| 3 | 蓝光 | 红光 | 绿光 I |
| 4 | — | 近红外 | 绿光 II |
| 5 | — | — | 黄光 |
| 6 | — | — | 红光 |
| 7 | — | — | 红边 |
| 8 | — | — | 近红外 |

SR8 的第 4 波段在 PSScene 中称为 *Green*，在合成产品中称为 *Green II*。下面两组配色均按显示通道顺序（R/G/B）排列。

- **[深圳湾](#深圳湾的潮滩)** · 近红外、红光、绿光 → SR4 用 `4/3/2`，SR8 用 `8/6/4`。Visual 没有近红外波段。
- **[莫尔格勒河](#莫尔格勒河的四季)** · 红光、绿光、蓝光 → Visual 用 `1/2/3`，SR4 用 `3/2/1`，SR8 用 `6/4/2`。

提取[红光与近红外时间序列](#读取时间序列)时，SR4 用 `--bands 3 4`，SR8 用 `--bands 6 8`。

### Quad 格网

**系列（Series）→ 合成图（Mosaic）→ 瓦片（Quad）**。系列确定产品和合成周期，每期合成图按格网切分成多块 **Quad**。下载计划中的 `mosaic_id` 标识合成图，`quad_id` 标识图内的瓦片。

**一次要下载多少块瓦片？** PS-GRiTS 按完整 Quad 下载。假设两个样地都在同一块瓦片内，连续三个月各有一期合成图。两个样地各匹配三期，合计只需下载 **3 块瓦片**（`quad_assets` = 3）。如果样地跨越两块瓦片，当期就需要两块。

[Planet 合成格网](https://docs.planet.com/data/imagery/mosaics/#mosaic-quads)采用 Web 墨卡托投影（EPSG:3857）。在第 15 级缩放下，赤道附近每个像元对应约 4.77 米，纬度越高，对应的地面距离越短。常见 Quad 为 **4096 × 4096 像元**，2016 年 1 月至 2017 年 6 月的 Global Monthly 产品为 **2048 × 2048 像元**。实际尺寸请查看合成图元数据中的 `grid.quad_size`。

每期每块 Quad 按原生格网写入 Zarr，并保留有效性掩膜。跨期比较同一像元前，先核对 `grid_id` 和 `band_schema_id` 是否一致。PSScene 则从归档的 TIFF [另建统一格网](#读取时间序列)。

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

### 制定下载计划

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

**[GRiTS 非商业软件许可 1.0](LICENSE)**　自有代码从本版（`0.1.1`）起免费用于非商业科研、教学和个人项目。**禁止商用及有偿交付**，包括高校承接的有偿委托项目、企业内部商业运营和收费 API。旧版及第三方材料保留原有条款。

- [存储结构与旧版月度库](docs/README.md) · [Basemap](docs/guides/basemaps.md) · [PSScene](docs/guides/scenes.md) · [格网与读取](docs/guides/scene_cube.md)
- [配色与几何对齐](docs/guides/visualization.md) · [选区与动画工作流](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md)。案例通过项目脚本制作，目前没有通用 GUI 启动命令。
- [源码版本 0.1.1](pyproject.toml) · [测试与发布范围](docs/development/publication.md)。影像的使用与再分发遵循 Planet 授权。

<details>
<summary>离线测试</summary>

```sh
python -m unittest discover -s tests -v
python tooling/check_pipeline.py
```

</details>
