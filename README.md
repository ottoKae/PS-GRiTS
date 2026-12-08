<p align="center">
  <img src="assets/logo.svg" width="224" height="189" alt="PS-GRiTS：橙色卫星轨道环绕 Basemap 拼接格网与 PSScene 叠放影像">
</p>

<p align="center">
  <em>按区域与时间获取 Planet 影像，构建可复用的光学时序库。</em>
  <br>
  <em>从合成底图到逐景多光谱，连接下载、分析与变化展示。</em>
</p>

<p align="center">
  <a href="#安装"><img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.12 及以上"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.1.0-orange" alt="当前源码版本 0.1.0"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-green" alt="代码许可证 Apache 2.0"></a>
</p>
<p align="center">
  <a href="#下载-basemap-合成影像"><img src="https://img.shields.io/badge/Basemap-mosaics-3776AB" alt="Basemap 合成影像"></a>
  <a href="#下载-planetscope-逐景影像"><img src="https://img.shields.io/badge/PSScene-multispectral-FE7402" alt="PSScene 逐景多光谱"></a>
</p>
---

输入区域与日期，检索并批量下载 **Basemap 合成影像**或 **PSScene 逐景多光谱**，复用本地数据完成分析与变化展示。

<table>
  <tr>
    <th width="50%">深圳湾 · 潮汐下的滩涂变化</th>
    <th width="50%">内蒙古莫尔格勒河 · 草原季节变化</th>
  </tr>
  <tr>
    <td align="center"><img src="assets/demos/shenzhen_bay_tides.gif" width="320" alt="深圳湾不同日期的水面与滩涂，近红外假彩色时序动画"></td>
    <td align="center"><img src="assets/demos/moergele_seasons.gif" width="320" alt="莫尔格勒河草原从绿色、枯黄到积雪的真彩色时序动画"></td>
  </tr>
  <tr>
    <td align="center">12 期观测 · 近红外假彩色</td>
    <td align="center">15 期观测 · 真彩色 · 从六月循环</td>
  </tr>
</table>

*影像来源：PlanetScope；展示为筛选后的不同日期观测，日期见各帧。点击文件可查看[深圳湾 GIF](assets/demos/shenzhen_bay_tides.gif)和[草原 GIF](assets/demos/moergele_seasons.gif)。*

## 从哪里开始

- **第一次使用**：先看[数据选择](#可以下载什么数据)，再[配置 API key](#注册账户与配置-api-key)、[安装工具](#安装)和[准备输入](#准备区域和日期)。
- **需要月度或季度底图**：使用 [Basemap 下载流程](#下载-basemap-合成影像)。
- **需要具体日期的多光谱影像**：使用 [PSScene 逐景下载流程](#下载-planetscope-逐景影像)。
- **已经下载了影像**：查看[数据读取与可视化](#数据保存读取与可视化)。
- **希望通过 Coding Agent 操作**：从[任务示例](#使用-coding-agent)开始。

## 安装

需要 **Python 3.12 或更新版本**。在仓库根目录创建并激活虚拟环境：

<details open>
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

激活后，各平台使用相同命令：

```sh
python -m pip install -e ".[quad,scenes]"
psgrits --help
```

[配置 API key](#注册账户与配置-api-key) 后运行 `psgrits series`，即可列出账户可访问的 Basemap 系列。

## 可以下载什么数据

| 产品 | 时间形式 | 波段 | 适合用途 | 工具中的选择 |
| --- | --- | --- | --- | --- |
| **Basemap Visual** | 周、双周、月、季度等合成产品 | RGB，通常另有透明度波段 | 地图浏览、景观变化展示、长期判读 | `basemap-catalog` 选择对应系列 |
| **Basemap SR4** | 由所选系列决定 | 蓝、绿、红、近红外 | 真／假彩色合成、植被分析 | 同上，选择四波段地表反射率系列 |
| **Basemap SR8** | 由所选系列决定 | 8 个多光谱波段 | 红边等多光谱分析 | 同上，选择八波段地表反射率系列 |
| **PSScene SR4** | 单次拍摄，保留采集时间 | 蓝、绿、红、近红外 | 追踪采伐、开荒、潮汐等变化过程 | `scene-plan --profile sr4` |
| **PSScene SR8** | 单次拍摄，保留采集时间 | 8 个多光谱波段 | 逐景多光谱分析 | `scene-plan --profile sr8`（默认） |
| **PSScene Visual** | 单次拍摄，保留采集时间 | RGB | 直接浏览自然色影像 | `scene-plan --profile visual` |

**怎么选：** 看月度景观可选 Basemap Visual；需要 RGB＋近红外可选 SR4；关注具体发生日期可选逐景 PSScene。Visual 是用于显示的彩色影像，没有近红外波段；SR 是地表反射率产品，可用于定量分析。

八波段依次为海岸蓝、蓝、绿 I、绿、黄、红、红边、近红外。PSScene 的 SR4／SR8 下载包含 UDM2 质量掩膜、XML 和影像元数据；Visual 下载包含影像与元数据。

Basemap 的周期来自供应商产品：查询三个月的月度系列，会取得三份月度影像，而不是自动合成一份季度影像。工具也可按 Mosaic ID 获取独立合成产品。实际可用产品、日期、区域和下载额度取决于账户授权，历史影像不一定具备八波段产品。

产品说明：[PlanetScope](https://docs.planet.com/data/imagery/planetscope/) · [Basemap / Mosaics](https://docs.planet.com/data/imagery/mosaics/)。

## 注册账户与配置 API key

使用前需要注册或开通 **Planet 账户**，并取得相应影像产品的访问权限。登录 [Planet](https://www.planet.com/)，在账户的 **My Settings** 页面取得 API key。PS-GRiTS 使用这个 key 调用 API；仅注册账户不等于获得所有影像的下载权限。[官方认证说明](https://docs.planet.com/develop/authentication/#obtaining-your-api-key)

<details open>
<summary>Windows · 输入并保存 API key</summary>

```powershell
$secureKey = Read-Host 'Planet API key' -AsSecureString
$env:PL_API_KEY = [System.Net.NetworkCredential]::new('', $secureKey).Password
[Environment]::SetEnvironmentVariable('PL_API_KEY', $env:PL_API_KEY, 'User')
Remove-Variable secureKey
```

以后若 IDE 终端没有读到已保存的 key，运行：

```powershell
$env:PL_API_KEY = [Environment]::GetEnvironmentVariable('PL_API_KEY', 'User')
```

</details>

<details>
<summary>Linux / macOS · 设置当前终端的 API key</summary>

```sh
export PL_API_KEY="你的API key"
```

</details>

请将 key 留在本机环境中，不写入代码或提交到 Git。PS-GRiTS 自动处理 API 认证和下载请求。

## 准备区域和日期

将 [示例配置](config/example) 复制到自己的任务目录，例如 `config/local/my_area/`，修改其中的区域与日期：

| 文件 | 内容 |
| --- | --- |
| `download_aois.geojson` | WGS84 经纬度区域边界；每个要素包含唯一的 `plot_id` |
| `time_windows.csv` | Basemap 的查询日期，`source_kind` 为 `basemaps` |
| `time_windows_scenes.csv` | 逐景查询日期，`source_kind` 为 `scenes` |
| `research_polygon.geojson` | 可选；用于下载后的地块覆盖与局部云量统计 |

时间窗口 CSV 示例（包含起止日期）：

```csv
window_id,plot_id,source_kind,start_date,end_date
site01-2025,site01,scenes,2025-01-01,2025-12-31
```

`plot_id` 与 GeoJSON 中的区域对应。多个区域或时间段可写在同一份配置中。

下面的 Basemap 流程下载与区域相交的完整 **Quad（影像瓦片）**；PSScene 流程下载完整景。需要按网页框选范围裁剪下载时，参见[选区与可视化工作流](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md)。

## 下载 Basemap 合成影像

下面的下载命令可用于 PowerShell、Bash 或 Zsh。以月度产品为例，将 `SERIES_ID` 换成 `psgrits series` 返回的所需系列 ID：

```sh
psgrits basemap-catalog --aois config/local/my_area/download_aois.geojson --windows config/local/my_area/time_windows.csv --series-id SERIES_ID --cadence monthly --output local-data/basemaps
```

打开输出的 `candidates.csv`，将需要下载的行设为 `selected=true`。如果需要全部匹配影像，可在检索时增加 `--select-all`。季度产品选择相应系列并改用 `--cadence quarterly`；也可用 `--mosaic-id` 指定一份合成影像。

将 `CANDIDATES.csv` 换成检索返回的路径，建立计划：

```sh
psgrits basemap-plan --candidates CANDIDATES.csv --output local-data/basemaps --budget-gib 16 --max-asset-mib 2048 --min-free-gib 10
```

将 `PLAN.json` 换成计划返回的路径，先查看首项，再下载并检查：

```sh
psgrits basemap-fetch --plan PLAN.json --output local-data/basemaps --max-items 1
psgrits basemap-fetch --plan PLAN.json --output local-data/basemaps --max-items 1 --execute
psgrits basemap-status --output local-data/basemaps
psgrits basemap-verify --output local-data/basemaps --report local-data/basemaps/verify.json
```

示例设置了 16 GiB 累计接收量、2048 MiB 单资产上限和 10 GiB 最低磁盘余量，可按任务调整；它们是本地资源设置，与 Planet 账户的面积配额不同。

> **Basemap 的 `--max-items N` 是计划的前 N 项，包含已完成项。** 继续下载需要增大 N；重复相同命令会复用已完成项。省略时默认处理前 16 项。

## 下载 PlanetScope 逐景影像

以下示例选择 **SR4：RGB＋近红外**。首先检索：

```sh
psgrits catalog --aois config/local/my_area/download_aois.geojson --windows config/local/my_area/time_windows_scenes.csv --output local-data/scenes
```

命令会显示候选 CSV 的路径。打开该表，根据日期、覆盖和云量信息选择影像，将对应行设为 `selected=true`，再建立计划：

```sh
psgrits scene-plan --candidates CANDIDATES.csv --windows config/local/my_area/time_windows_scenes.csv --aois config/local/my_area/download_aois.geojson --output local-data/scenes --profile sr4 --budget-gib 16 --max-asset-mib 2048 --min-free-gib 10
```

`CANDIDATES.csv` 为检索返回的候选表。下一步将 `PLAN.json` 和 `PLAN_ID` 分别换成计划返回的 `plan` 路径与 `plan_id`：

```sh
psgrits scene-fetch --plan PLAN.json --output local-data/scenes --max-items 2
psgrits scene-fetch --plan PLAN.json --output local-data/scenes --max-items 2 --execute
psgrits scene-status --plan-id PLAN_ID --output local-data/scenes
psgrits scene-verify --plan-id PLAN_ID --output local-data/scenes --report local-data/scenes/verify.json
```

> **PSScene 的 `--max-items N` 是每批最多 N 景。** 重复执行同一下载命令会接续未完成批次，或下载下一批，与 Basemap 的前 N 项不同。

需要八波段或自然色成品时，将 `--profile sr4` 分别改为 `sr8` 或 `visual`。

目录中的整景云量可用于初筛，目标地块是否清晰还需查看局部影像或 UDM2。当前候选表的资产提示按 SR8 生成，SR4／Visual 的具体资产可用性由下载阶段按所选产品检查。

## 数据保存、读取与可视化

Basemap 与逐景影像分别保存到各自的输出目录：

| 数据 | 本地保存形式 | 读取方式 |
| --- | --- | --- |
| Basemap | 原生格网 Zarr、来源元数据、SQLite 与 Parquet 索引 | Python 读取像元、区域窗口或时序 |
| PSScene | 原始 TIFF、随产品提供的 UDM2／XML、JSON 元数据和索引 | QGIS、Rasterio 或其他 GeoTIFF 工具 |
| PSScene 格网时序库（可选） | 从已下载 TIFF 生成的统一格网 Zarr 与索引 | 点位时序和批量区域读取 |

**新版 Basemap 归档保留原生像元、波段及掩膜，入库后不保留中间 TIFF。** PSScene 原始 TIFF 则保留；需要统一空间格网时，可在下载后建立派生库，具体见 [Scenes 格网运行指南](docs/guides/scene_cube.md)。

已有 Basemap 下载后，用 Python 打开第一份观测并读取一个 10×10 像元窗口：

```python
import zarr
from psgrits.basemap_archive import records
root = "local-data/basemaps"
group = zarr.open_group(f"{root}/{records(root)[0]['store_path']}", mode="r")
print(group["image"]["band_1"][0, 100:110, 100:110])
```

这里读取第一个波段的原始值；对应有效掩膜为 `image/mask_1`。跨日期读取见 [Basemap 读取接口](docs/guides/basemaps.md)。

多光谱影像常用组合如下，数字为从 1 开始的波段编号：

| 产品 | 真彩色 R／G／B | 近红外假彩色 NIR／R／G |
| --- | --- | --- |
| SR4 | 3／2／1 | 4／3／2 |
| SR8 | 6／4／2 | 8／6／4 |

SR 快视图需要设置显示范围和亮度；显示调整只作用于预览，不改变科学数据。Visual 可直接使用产品自带颜色。制作时间对比时，使用一致的显示参数和空间范围。

仓库的[选区与可视化工作流](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md)涵盖网页快视选区、裁剪下载、几何对齐，以及真／假彩色 PNG、对照 PPT、大 GIF 和微信小 GIF。该流程复用项目脚本，尚未封装为一个通用 GUI 启动命令。

## 使用 Coding Agent

在仓库中，可以把区域、时间和产品需求直接交给 Agent。例如：

> 阅读 `.agents/skills/ps-grits-stand-downloads/SKILL.md`。使用 `config/local/my_area/` 的区域与日期，检索 PSScene 四波段地表反射率影像。先列出候选日期、覆盖与云量，再按选定清单下载到 `local-data/scenes/`，最后报告文件位置与完成情况。

需要网页选区、真／假彩色对比、PPT 或 GIF 时，使用[选区与可视化技能](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md)。Agent 调用的是同一套下载与读取工具，API key 仍从本机环境读取。

## 更多文档

<details>
<summary>工具使用了哪些 Planet API？</summary>

| API | 用途 | 对应操作 |
| --- | --- | --- |
| [Basemaps API](https://docs.planet.com/develop/apis/basemaps/) | 查询系列、Mosaic 和 Quad，下载合成影像 | `series`、`basemap-*` |
| [Data API](https://docs.planet.com/develop/apis/data/) | 按区域和日期检索逐景影像 | `catalog` |
| [Orders API](https://docs.planet.com/develop/apis/orders/) | 提交逐景订单并取得交付文件 | `scene-fetch --execute` |

</details>

| 需要了解 | 文档 |
| --- | --- |
| Basemap 产品、归档结构与 Python 读取 | [Basemap 多产品与多周期](docs/guides/basemaps.md) |
| 逐景 TIFF、索引和下载实现 | [Scenes 下载与归档](docs/guides/scenes.md) |
| 建立格网库、点位与窗口读取 | [Scenes 格网运行指南](docs/guides/scene_cube.md) |
| 现有数据结构与旧版月度库 | [数据存储与能力说明](docs/README.md) |
| 网页选区、颜色设置与动画交付 | [可视化工作流](.agents/skills/ps-grits-roi-visual-delivery/SKILL.md) |
| AI 辅助检索与批量下载 | [下载技能](.agents/skills/ps-grits-stand-downloads/SKILL.md) |
| 开发测试与发布范围 | [发布指南](docs/development/publication.md) |

开发测试：

```sh
python -m unittest discover -s tests -v
python tooling/check_pipeline.py
```

<details>
<summary>LOGO 图例</summary>

拼接格网代表 Basemap，叠放影像代表 PSScene，橙色轨道代表卫星观测。

</details>
