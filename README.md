<p align="center"><img src="assets/logo.svg" width="224" height="189" alt="PS-GRiTS — a tiled Basemap mosaic and stacked PSScene image frames within an orange orbit"></p>

PS-GRiTS 按研究区域和时间窗口检索、下载并管理 **Planet Basemap** 与 **PlanetScope PSScene** 影像，支持数据复用、断点恢复和归档核验。它以 Zarr、SQLite 和 Parquet 组织本地数据，保留来源元数据与逐景原件，为样地验证和光学时序分析提供可追溯的数据基础。

PS-GRiTS discovers, downloads and manages **Planet Basemap** and **PlanetScope PSScene** imagery by study area and time window, with archive reuse, recovery and verification. It organizes local data with Zarr, SQLite and Parquet, retaining source metadata and original scene assets for traceable plot validation and optical time-series analysis.

以下是当前仓库的下载与归档范围。Scenes 当前限定 PSScene，默认 8 波段 SR。实际可下载数据取决于账户权限、区域、日期和目录资产。

开发版状态（2026-09-27）：已完成 13 项审查问题修复，130 项离线测试通过；周期和真实产品验收范围见下表。[修复及发布准备回执](docs/evidence/publication_ready_20260927.md)

| 数据产品 | 时间 / 波段 | 管线入口 | 本地归档 | 当前支持与验证范围 |
| --- | --- | --- | --- | --- |
| **Basemap：Visual**（含目录中的全球/定制系列） | 来源实际周期；通常 RGB＋Alpha | `basemap-catalog → basemap-plan → basemap-fetch` | 原生格网、无损像元 Zarr＋Parquet；不同来源/产品独立 store | 已完成真实月度、季度各一 Quad 下载、核验、复用及同归档产品隔离；其他变体待验收 |
| **Basemap：SR4 / SR8**（normalized 与 non-normalized 分开） | 4 / 8 个科学波段；TIFF 可能另含 Alpha | 同上 | 保留实际 dtype、全部波段和 mask；独立 Zarr＋Parquet | 不套用 Visual JPEG 编码；不按波段数猜测辐射处理 |
| Basemap：SuperRes、SkySat Visual、独立/其他 Mosaic | 以账户目录和实际 GeoTIFF 为准 | 同上；可用 `--mosaic-id` 或 `--all-mosaics` | 同上；未知产品按 Mosaic 隔离 | 主影像走通用路径；confidence、UDM2、sourcetrace 等独立附件尚未接入新管线 |
| **Basemap：常规周、双周、月、季** | 周期取自供应商目录 | 同上；`--cadence weekly / biweekly / monthly / quarterly`，可重复选择 | 每个观测/来源版本独立 Zarr，Parquet 组织时序 | 月/季已有真实验收；周/双周通过离线目录与存储测试，真实供应依账户而定 |
| Basemap：历史半年、年度、自定义周期 | 仅在账户目录实际供应时存在 | 同上；显式选择 `semiannual / annual / custom` | 与常规周期隔离存储 | 保留兼容入口；半年/年度尚未真实下载验收，不自动合成 |
| Basemap：旧月度 Visual B0 | 每月合成；RGB＋Alpha | `catalog → quad-plan → quad-fetch` | 年度 12 槽 Zarr＋SQLite/JSON | 已有真实 B0 验收；保留原路径，使用独立输出根 |
| **PSScene：`sr8`（默认）** | 逐景；8 波段地表反射率（SR） | `catalog → scene-plan --profile sr8 → scene-fetch` | 完整 SR TIFF＋UDM2＋XML＋item JSON；Parquet 索引 | 已完成 8 景、32 资产真实 canary；不自动降级到 SR4 |
| PSScene：`sr4` | 逐景；4 波段 SR | `scene-plan --profile sr4 → scene-fetch`（先运行 `catalog`） | 完整 SR TIFF＋UDM2＋XML＋item JSON；Parquet 索引 | 已接入产品配置与下载路径，未单独真实验收 |
| PSScene：`visual` | 逐景；RGB 可视化影像 | `scene-plan --profile visual → scene-fetch`（先运行 `catalog`） | 完整 Visual TIFF＋item JSON；Parquet 索引 | 已接入产品配置与下载路径，未单独真实验收；该包不保证 UDM2 |
| **PSScene：格网时序派生库** | 保留同日多景；固定区域 UTM 或明确指定的完整格网 | `scene-fetch --cube-output ...` 或独立 `scene-cube-plan → scene-cube-build` | 每个观测×tile 独立 Zarr＋SQLite＋Parquet；单景 TIFF 原件保留 | 已通过东部 DRC 历史 SR8 三景、两日期、12 切片真实存储/读取验收；自动与分步路径均实测；其他 profile 待验收 |
| 其他 Scenes 产品 / item types | 例如其他 Analytic、Basic bundles 或 SkySat | 当前无对应 `scene-plan` profile | 未支持 | Planet 提供某产品不等于本仓库已经接入 |

**时间窗口不等于产品周期。** 选择月度系列，用季度、半年、全年窗口可以取得对应的多份月度成品；选择季度系列才会取得供应商季度成品。新 `basemap-*` 管线已解除月度限制。Planet 标准周期为周、双周、月、季；半年、年或自定义产品是否存在仍须查看账户目录。[官方产品与周期](https://docs.planet.com/data/imagery/mosaics/)

例如，月度 series 查询 `2025-01-01` 至 `2025-03-31`，在目录覆盖完整时对应 1、2、3 月的三个 Mosaic。新管线为每个 Mosaic/Quad/来源版本建独立 Zarr，不将季度观测放入月槽。产品属性不全时按 Mosaic 保守隔离，名称、原始周期、时间范围、真实格网和波段信息均可追溯。具体规则和边界见 [Basemap 多产品、多周期实现及审查记录](docs/basemap_multicadence_design.md)。

**当前存储结构：** 新 Basemap 为 Zarr＋SQLite＋Parquet；旧月度 B0 为 Zarr＋SQLite/JSON；Scenes 原件为 TIFF＋SQLite＋Parquet，另可建立独立的格网 Zarr＋SQLite＋Parquet 派生库。现有原件下载流程与派生库分别管理，见 [仓库能力与格网时序存储评估](docs/capabilities_and_storage.md)。

**Scenes 格网化已实现最小闭环。** 可选固定区域 UTM 3 m，或复制一份已验证 Basemap representation 的完整 CRS、affine、宽高。影像与 UDM2 使用 nearest，逐波段有效性和质量分别保存，同日多景与来源修订保留。3 m 交付像元不代表全球原始成像分辨能力相同；相同 Quad ID 也不足以证明像元对齐。参见 [运行指南](docs/scenes_cube_usage.md) 与 [设计及实施状态](docs/scenes_gridded_zarr_design.md)。

**已吸收 GF-GRiTS 的分层、分带和核心归属约束。** UTM 为主分析格网，Quad 为独立对照产品；保留 6144 m 核心，邻域按需读取。新计划核验完整 AOI 的 UTM 经度带/半球并冻结用途和归属；新增邻域读取、分数覆盖和椭球地图面积函数。东部 DRC 实测已覆盖完整像元一致性和本机查询基线，真实多日期配准、分类和统计面积精度仍待验收，详见 [真实下载回执](docs/evidence/scenes_drc_real_validation_20260926.md) 与 [完成门槛](docs/scenes_gridded_zarr_design.md#111-已完成基线与下一轮顺序)。

像元快速调用、分类和面积估算的适用性见 [开源证据与下游分析评审](docs/scenes_grid_downstream_review.md)：依据 34 组一手资料，补充了查询布局、Xarray 互操作、空间/时间验证、分数覆盖和误差校正面积。Zarr 不自动保证单点查询快；UTM 3 m 也不是严格等积，正式下游能力仍需实测验收。

新 Basemap 在冻结产品内按 Mosaic/Quad 去重，多地块、多窗口复用同一来源；跨系列描述不同的产品保守分开。Scenes 按 Scene、产品和处理身份管理资产，并按文件内容去重。两者均支持计划、下载、恢复与核验；新 Basemap 目前不计算附件驱动的云质量指标。

## 安装

需要 Python 3.12+。在仓库目录运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[quad,scenes]"
$exe = (Resolve-Path '.\.venv\Scripts\psgrits.exe').Path
```

## 配置 Planet API key

在 Planet 账户页面的 **My Settings / User Settings** 获取 API key。Planet 说明见 [Authentication](https://docs.planet.com/develop/authentication/) 和 [Manage your account](https://docs.planet.com/platform/get-started/manage-account/)。API key 与账户密码同等敏感，不要写入仓库、脚本、CSV、日志或聊天记录。

首次在 Windows 当前用户范围保存，并让当前 PowerShell 立即可用：

```powershell
$secureKey = Read-Host 'Planet API key' -AsSecureString
$plainKey = [System.Net.NetworkCredential]::new('', $secureKey).Password
[Environment]::SetEnvironmentVariable('PL_API_KEY', $plainKey, 'User')
$env:PL_API_KEY = $plainKey
Remove-Variable plainKey, secureKey
```

以后打开新终端，或 IDE 没有继承刚保存的变量时，只需把 User 范围的值导入当前进程，不必重新输入 key：

```powershell
$env:PL_API_KEY = [Environment]::GetEnvironmentVariable('PL_API_KEY', 'User')
if (-not $env:PL_API_KEY) { throw 'PL_API_KEY is not configured for this Windows user.' }
[bool]$env:PL_API_KEY
& $exe series
```

`True` 只表示当前进程有值；`series` 能列出系列才证明认证请求成功。它仍不代表账户拥有所有产品、区域和历史日期的下载权限。Linux/macOS 在启动命令的环境中设置 `PL_API_KEY`；不要把真实值提交到 `.env`。

## 输入

- 下载 AOI：WGS84 GeoJSON FeatureCollection，每个要素有唯一 `plot_id`。AOI 只用于选择完整 Quad 或关联 Scene。
- 研究地块：用于最终覆盖和 UDM2 局部质量统计，保留真实边界。
- 时间窗口 CSV：至少包含 `window_id,plot_id,source_kind,start_date,end_date`；日期包含首尾。
- 输出根：Basemap 与 PSScene 使用不同目录；恢复时沿用原计划和原输出根。

[合成示例配置](config/example)展示了 GeoJSON 和窗口格式，不包含真实研究边界或标签。复制到 `config/local/<任务>/` 后替换为自己的输入；请勿直接把示例当作已经验证的可下载样区。

## Basemap：多产品、多周期 → 独立 Zarr＋Parquet

使用新的空输出根，不能与旧 `quad-*` 或 Scenes 归档混用。以下命令先检索目录、冻结选择和预算，再执行完整 Quad 主影像下载。

```powershell
$cfg = '.\config\example' # 先复制并替换为自己的真实 AOI/时间
$basemapOut = 'local-data/Basemap_native_v2'

$found = & $exe basemap-catalog --aois "$cfg\download_aois.geojson" `
  --windows "$cfg\time_windows.csv" --all-mosaics `
  --cadence weekly --cadence biweekly --cadence monthly --cadence quarterly --select-all `
  --output $basemapOut | ConvertFrom-Json

# 可将 --all-mosaics 换成 --series-id <实际ID> 或 --mosaic-id <实际ID>。
# 可重复 --series-id / --mosaic-id / --cadence；省略 --windows 表示不限制时间。
# 只需一种周期时只保留对应 --cadence；省略 --cadence 保留全部目录周期。
# 省略 --select-all 时，先在 candidates.csv 将所需行 selected 改为 true。
$created = & $exe basemap-plan --candidates $found.candidates --output $basemapOut `
  --budget-gib 16 --max-asset-mib 2048 --min-free-gib 100 | ConvertFrom-Json
$basemapPlan = $created.plan

# 预览不下载；执行计划前 1 个来源。后续扩大 --max-items N 的前缀。
& $exe basemap-fetch --plan $basemapPlan --output $basemapOut --max-items 1
& $exe basemap-fetch --plan $basemapPlan --output $basemapOut --max-items 1 --execute
& $exe basemap-status --output $basemapOut
& $exe basemap-verify --output $basemapOut --report "$basemapOut\qa\verify.json"
```

`--cadence` 按目录的原始 `interval` 筛选，多个值取并集；不根据产品名称猜周期，不把时间窗口当成合成周期。显式筛选不匹配的候选会被排除，并在 `catalog.json` 留下诊断。历史/扩展产品仍可选择 `semiannual`、`annual`、`custom` 或 `unknown`；未知周期必须由用户结合来源元数据判断。

`--select-all` 只选择目录判定合格的候选。未知时间、端点不明确和权限问题会记入 `catalog.json`；可明确指定 Mosaic，或审核后手动选择未知时间候选。时间筛选依据原始 acquisition range，不伪造自然月/季度起止日。目录可见不等于有下载权限；403/404 会保留诊断，其余认证/服务错误会报错。

每次执行后发布 `index/<generation>/observations.parquet`；`basemap-index --output $basemapOut` 可重新发布。Zarr 保存各波段原生像元、mask 和完整属性，Parquet 保存来源、路径、时间与身份。临时 TIFF 验证入库后清理，源字节 SHA256 保留；它不是 TIFF 原件备份。通用路径保留解码像元，不保留原 JPEG 压缩字节。

2026-09-26 已完成 2026 年 1 月 Visual 的真实单 Quad 测试：接收 18.902 MiB，512 个像元/mask 窗口核验通过，重跑新增接收量为 0。详见 [真实测试回执](docs/evidence/basemap_native_smoke_20260926.md)。

同日又完成 **2026 Q1 季度成品**测试，接收 20.769 MiB；与月度放在同一归档仍分属独立 Zarr，旧快照保持有效。完整账户目录有 244 个月度、42 个季度 Mosaic，半年/年度为 0，后两者未能真实下载验收。详见 [多周期测试与目录核查](docs/evidence/basemap_multicadence_smoke_20260926.md)。

这里的“0”仅表示本 Key 当前目录未返回对应产品。查询没有 AOI/日期过滤，改变分页大小并逐系列核对后 ID 集合仍一致；未发现客户端漏检，不能据此断言 Planet 不存在这些产品。历史 NICFI 确有半年 Basemap；年度发布与全年合成也须区分，详见上述回执与 [产品存在性复核](docs/scenes_gridded_zarr_design.md#2-半年年度-basemap已排除什么尚不能确定什么)。

同一计划重跑固定读取原版本。若希望重新取得供应商修订，重新运行 `basemap-plan` 并增加 `--refresh`，保存返回的新计划路径；新旧 Zarr 均保留。`--max-items N` 包含已完成条目，表示计划的前 N 项，不是再下载 N 项。总预算按计划累计失败、重试和成功接收量。

Zarr 是独立目录式 store；本版每个 store 只有一个观测，跨时间按 Parquet 和 `read_timeseries()` 读取，不能将其父目录直接当成一个年度 `open_zarr` 数据集。多产品读取需明确指定产品 ID，兼容格网和波段才允许堆叠。完整读取示例、元数据字段和后续优化见 [实现文档](docs/basemap_multicadence_design.md)。

## Basemap：旧月度 Visual B0 路径

先用 `series` 查看账户可访问的系列，再选择月度 series；月度 Visual 的示例如下。`--batch-months 3` 仅表示本地批次最多分组三个 Mosaic，不会生成季度合成影像。

```powershell
$cfg = '.\config\example' # 替换为自己的配置目录
$out = 'local-data/W16_007360_quad_zarr'
$series = '替换为账户可访问的月度 Visual series ID'

& $exe catalog --aois "$cfg\download_aois.geojson" --windows "$cfg\time_windows.csv" `
  --series-id $series --select-all --output $out

$candidates = '替换为 catalog 输出的 candidates.csv'
& $exe quad-plan --candidates $candidates --aois "$cfg\download_aois.geojson" `
  --series-id $series --output $out
$plan = "$out\plans\quad_plan.json"

# 预览，不下载
& $exe quad-fetch --plan $plan --output $out --max-batches 1 `
  --workers 2 --max-asset-mib 512 --min-free-gib 100 --format zarr --zarr-layout b0

# 执行首批；扩大前缀会继续处理后续批次，已提交来源自动复用
& $exe quad-fetch --plan $plan --output $out --max-batches 1 `
  --workers 2 --max-asset-mib 512 --min-free-gib 100 --format zarr --zarr-layout b0 --execute
& $exe quad-status --output $out
```

`catalog` 只检索。`quad-plan` 按各月 Quad bbox 与 AOI 的空间相交生成 Quad–地块多对多关系，并以 `(mosaic_id, quad_id)` 去重。B0/Smonth 保留兼容 Visual TIFF 的原 JPEG 编码块和解码像元，不生成中间 TIFF；Alpha 和 mask 使用无损编码。每个年度基库固定 12 个月槽位，未提交槽位不能当作有效零值。默认 `quad-fetch` 仅下载主影像，不附带 UDM2；Alpha 表示覆盖，不能代替云掩膜。

需要保留供应商 TIFF 原件时，使用 `quad-fetch --format cog` 并指定独立输出根。`--zarr-layout legacy` 是解码像元的通用写入路径；其他 Basemap 产品须先确认 dtype、波段、mask 和源文件布局，不能套用 Visual 的 B0 验收结论。

`--max-batches N` 表示计划的前 N 批，而不是“再下载 N 批”。Basemaps API 的多月批次由本地调度；本仓库的 `quad-run` Orders 路径每单只处理一个 Mosaic，不同月份拆单。同一 Mosaic 的无 merge 订单最多包含 500 个 Quad。大任务的批次上限、持久预算和恢复规则见 [B0 生产计划](docs/b0_production_plan.md)。

## Scenes：PSScene 逐景下载（默认 8 波段 SR＋UDM2）

`scene-plan` 默认 profile 是 `sr8`，对应 `PSScene / analytic_8b_sr_udm2`：

- 8 波段 surface reflectance TIFF；
- UDM2 TIFF；
- analytic XML；
- item metadata JSON。

可显式选择 `--profile sr4`（`analytic_sr_udm2`）或 `--profile visual`（`visual`）；一个冻结计划使用一个 profile，多产品需分别建计划。这里的“默认 8 波段”是本仓库新 Scenes 管线的默认配置，不表示每景、每个历史日期都存在 8 波段资产。SR8 的波段顺序为 coastal blue、blue、green I、green、yellow、red、red edge、NIR；SR4 为 blue、green、red、NIR。产品定义见 [PSScene 规格](https://docs.planet.com/data/imagery/planetscope/) 和 [Orders bundles](https://docs.planet.com/develop/apis/orders/product_bundles/)。

当前下载支持完整 Scene (`full_scene`)；不自动按 scene 级云量排除。`scene-fetch` 保留 TIFF 原件，可增加 `--cube-output` 自动建库，也可之后用 `scene-cube-*` 分步生成格网 Zarr。先在短事件窗口检索，再在生成的 `candidates.csv` 中冻结所需行的 `selected=true`。候选表的资产/权限提示目前按 SR8＋UDM2 标记；执行时才按冻结 profile 检查具体资产，因此该提示不能用来判定 SR4/Visual 不可下载。

旧 `download --bundle` 是独立的按 AOI 裁剪入口，默认仍为 4 波段 `analytic_sr_udm2`，不具备这里的完整 Scene 归档与 Parquet 管线。新任务使用下面的 `scene-plan` / `scene-fetch` 流程。

```powershell
$sceneOut = 'local-data/PSScene_event_windows'
$aois = '.\config\example\download_aois.geojson' # 替换为自己的 AOI
$research = '.\config\example\research_polygon.geojson'
$windows = '.\config\example\time_windows_scenes.csv'

# 只检索；不提交订单
& $exe catalog --aois $aois --windows $windows --output $sceneOut
$candidates = '替换为 catalog 输出且已冻结 selected 列的 candidates.csv'

# 总接收预算、单资产上限和最低磁盘余量属于本计划，必须显式冻结
$created = & $exe scene-plan --candidates $candidates --windows $windows --aois $aois `
  --output $sceneOut --profile sr8 --budget-gib 16 --max-asset-mib 2048 --min-free-gib 500 |
  ConvertFrom-Json
$plan = $created.plan
$planId = $created.plan_id

# 预览下一批，不下单
& $exe scene-fetch --plan $plan --output $sceneOut --max-items 8

# 核对 Scene IDs、预算和输出根后，提交同一冻结批次
& $exe scene-fetch --plan $plan --output $sceneOut --max-items 8 --execute
& $exe scene-status --plan-id $planId --output $sceneOut
& $exe scene-verify --plan-id $planId --output $sceneOut `
  --report "$sceneOut\qa\scene_verify.json"
& $exe scene-audit --plan-id $planId --research-polygons $research --output $sceneOut
```

`scene-fetch --max-items N` 在没有未完成 submission 时选择下一批尚未完成的 Scene，与 Basemap 的批次前缀语义不同。恢复时先沿原 submission 的冻结请求接续，即使部分 observation 已提交或本次 `max-items` 改变，也不重新为剩余景下单。保留原 `plan`、`plan_id` 和输出根；计划被修改时在请求前拒绝。创建订单的 POST 不自动重试，提交结果不明时保留 `post_unknown` 并要求核对已有订单。响应体先记账再写 `.part`，失败、中断和重试的接收量仍计入持久预算。

真实 W16 canary 已完成 8/8 Scene、32/32 资产复验，接收约 6.01 GiB；它验证了当前 SR8＋UDM2 完整景路径，但不代表其他 profile、clip 或大规模并行已经验收。详见 [实现契约](docs/scenes_tiff_parquet_implementation.md)和 [真实 canary 回执](docs/evidence/scenes_canary_execution_20260921.md)。

## Scenes：本地原件 → 格网 Zarr＋Parquet

既可以在下载后自动保存两种成果，也可以分步执行。`scene-fetch` 默认只保留原件；增加 `--cube-output` 则在本批 TIFF 核验提交后自动生成独立 Zarr：

```powershell
# 使用已经冻结的 scene-plan；EPSG 32717 仅为区域示例。
& $exe scene-fetch --plan $plan --output $sceneOut --max-items 2 `
  --cube-output 'local-data/PSScene_grid' --utm-epsg 32717 `
  --budget-gib 16 --min-free-gib 10 --execute
```

去掉 `--execute` 可先预览。两个目录须独立且互不嵌套；`--budget-gib` 为每批 Zarr 派生预算，原件接收仍受 source plan 的预算约束。Zarr 失败保留 TIFF，重复相同命令先恢复本批，不重复下单；已有原件也可直接补建。若选择分步执行，使用下面的独立命令。

派生步骤不需要 token，也不提交 Planet 订单。`--source-root` 必须指向实际存在的 Scenes 原件归档；`--output` 使用独立输出根。以下 EPSG 32717 仅为区域示例，应明确选择研究区投影：

```powershell
$cubeOut = 'local-data/PSScene_grid'
$created = & $exe scene-cube-plan --source-root $sceneOut --source-plan-id $planId `
  --output $cubeOut --utm-epsg 32717 --resolution 3 --tile-size 2048 `
  --chunk-size 512 --budget-gib 16 --min-free-gib 10 | ConvertFrom-Json
$cubePlan = $created.plan
& $exe scene-cube-build --plan $cubePlan --source-root $sceneOut --output $cubeOut --max-slices 2
& $exe scene-cube-build --plan $cubePlan --source-root $sceneOut --output $cubeOut --max-slices 2 --execute
& $exe scene-cube-status --output $cubeOut
& $exe scene-cube-verify --output $cubeOut --report "$cubeOut\verify.json"
```

`--max-slices N` 是冻结计划的前 N 个切片，包含已完成项；重复执行核验并复用，扩大前缀继续后续项。`--grid` 可提供明确格网 JSON；`--basemap-root` 配合 `--basemap-representation-id` 可沿用准确的 Basemap 格网。点查询、Python 批量点/窗口读取、质量策略和恢复说明见 [Scenes cube 运行指南](docs/scenes_cube_usage.md)。

当前支持 `sr8/sr4/visual` 的处理参数；2026-09-26 已真实下载东部 DRC 的三景历史 SR8 并生成 12 个 Zarr 切片，全格网约 5033 万空间像元及掩膜核对通过，SR4/Visual 尚需独立验收。输出是原始 DN，未自动转为反射率；缺少质量信息时，默认 `clear-only` 不返回有效晴空值。新原件、双输出/分步执行、复用和性能记录见 [真实下载回执](docs/evidence/scenes_drc_real_validation_20260926.md)。

## 预览、质量与数据位置

以下预览工具适用于旧月度 B0/legacy Visual Zarr，其 RGB 为 1/2/3、Alpha 为 4；新原生分段库请使用实现文档的读取接口。`--stretch none` 不做拉伸：

```powershell
.\.venv\Scripts\python.exe tooling\preview_zarr.py --store $store --month 2025-12 `
  --stretch none --max-size 4096 --output "$out\qa\quicklook_2025-12.png"
& $exe quad-verify --output $out --report "$out\qa\pixel_integrity.json"
```

PSScene SR8 的自然色 RGB 为 6/4/2。`none` 将完整 uint16 范围映射到 PNG，通常偏暗；`p2-p98` 只改善显示，不修改原 TIFF：

```powershell
& $exe scene-preview --asset-id $assetId --output-root $sceneOut `
  --stretch p2-p98 --output "$sceneOut\derived\preview.png"
```

Scene 级 `cloud_cover` 不能替代地块局部 UDM2。分别报告影像提交、影像完整性、UDM2 是否存在、有效覆盖率和局部云量；未知质量不能记为 0% 云量。

主要目录：

```text
Basemap 新版: cubes/ + basemap.sqlite + index/<generation>/observations.parquet
Basemap 旧月度: cubes/ + provenance/ + operations.sqlite
PSScene: objects/ + orders/ + plans/ + index/snapshots/ + operations.sqlite
```

Scenes 原件归档的 `index/CURRENT.json` 指向已发布的 Parquet generation，包含 `scenes`、`assets`、`observations`、`bands`、`memberships`、`windows`、`quality` 七张表；`scene-index --output $sceneOut` 可重新导出索引。该索引关联原始 TIFF。独立的 Scene cube 根保存派生 Zarr 与 `slices.parquet`，见 [运行指南](docs/scenes_cube_usage.md) 和 [本轮执行记录](docs/evidence/scenes_grid_workflow_execution_20260926.md)。

原始影像、Zarr、SQLite、运行目录和凭据不进入 Git。仓库只保留代码、测试、配置模板和压缩后的执行证据。

公开版本使用合成配置；历史真实 AOI、标签、候选清单和冻结运行清单留在本地，执行回执仅公开脱敏摘要。上传前检查待提交内容及历史边界，见 [发布说明](docs/publication.md)。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tooling\check_pipeline.py
```

PS-GRiTS 的 Codex 操作 skill 位于 [`.agents/skills/ps-grits-stand-downloads`](.agents/skills/ps-grits-stand-downloads)。

## AI 操作入口

使用 `$ps-grits-stand-downloads` 处理 PlanetScope 的检索、规划、下载、恢复和审计；仓库级约定见 [`AGENTS.md`](AGENTS.md)。先读取 skill、README 和相关 CLI `--help`，再执行 `catalog` 或计划命令。没有明确执行授权时只做检索和预览，不提交订单。
