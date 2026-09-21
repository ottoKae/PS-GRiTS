# PS-GRiTS

PS-GRiTS 为样地验证提供两条 PlanetScope 数据路径：

| 数据 | 适合的任务 | 本地归档 |
| --- | --- | --- |
| Monthly Basemap | 长时间序列筛查、月度变化定位 | 完整 Quad → 原生格网年度 Zarr `(time,y,x)` |
| PSScene | 候选事件窗口的逐景核查与定量分析 | 完整 8 波段 SR TIFF＋UDM2＋XML＋item JSON |

Basemap 按月和 Quad 去重，多地块复用同一份影像；PSScene 按 Scene 去重并保存供应商原件。两条路径都先检索和冻结计划，再执行下载、恢复、核验和质量审计。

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

[W16 示例配置](config/w16_007360)展示了 GeoJSON 和窗口格式。

## Monthly Basemap：完整 Quad → Zarr

```powershell
$cfg = '.\config\w16_007360'
$out = 'D:\PlanetScope_plot_validation\W16_007360_quad_zarr'
$series = '431b62a0-eaf9-45e7-acf1-d58278176d52' # 示例；以账户实际 series 为准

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

`catalog` 只检索。`quad-plan` 按月度实际 footprint 生成 Quad–地块多对多关系，并以 `(mosaic_id, quad_id)` 去重。B0/Smonth 保留 Visual TIFF 的原 JPEG 编码块和解码像元，不生成中间 TIFF；Alpha 和 mask 使用无损编码。每个年度库固定 12 个月槽位，未提交槽位不能当作有效零值。

`--max-batches N` 表示计划的前 N 批，而不是“再下载 N 批”。Basemaps API 的多月批次由本地调度；若使用 Orders 获取附件，一单只能包含一个 Mosaic，不同月份不能共单。同一 Mosaic 的无 merge 订单最多包含 500 个 Quad。大任务的批次上限、持久预算和恢复规则见 [B0 生产计划](docs/b0_production_plan.md)。

## PSScene：事件窗口的 8 波段 SR＋UDM2

默认 profile 是 `sr8`，对应 `PSScene / analytic_8b_sr_udm2`：

- 8 波段 surface reflectance TIFF；
- UDM2 TIFF；
- analytic XML；
- item metadata JSON。

当前只支持完整 Scene (`full_scene`)；不自动按 scene 级云量排除，也不把 TIFF 转成 Zarr。先在短事件窗口检索，再在生成的 `candidates.csv` 中冻结所需行的 `selected=true`。

```powershell
$sceneOut = 'D:\PlanetScope_plot_validation\PSScene_event_windows'
$aois = '.\config\w16_007360\download_aois.geojson'
$research = '.\config\w16_007360\research_polygon.geojson'
$windows = '.\config\w16_007360\time_windows_scene_canary_20260921.csv'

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

`scene-fetch --max-items N` 每次选择下一批尚未完成的 Scene，与 Basemap 的批次前缀语义不同。恢复时保持同一 `plan`、`plan_id` 和输出根；已有 `order_id` 时继续原订单，不因等待超时或签名链接过期而重复 POST。接收流先写 `.part`，失败、中断和重试已接收字节都计入持久预算。

真实 W16 canary 已完成 8/8 Scene、32/32 资产复验，接收约 6.01 GiB；它验证了当前 SR8＋UDM2 完整景路径，但不代表其他 profile、clip 或大规模并行已经验收。详见 [实现契约](docs/scenes_tiff_parquet_implementation.md)和 [真实 canary 回执](docs/evidence/scenes_canary_execution_20260921.md)。

## 预览、质量与数据位置

Basemap Visual Zarr 的 RGB 为 1/2/3，Alpha 为 4。`--stretch none` 不做拉伸：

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
Basemap: cubes/ + provenance/ + operations.sqlite
PSScene: objects/ + orders/ + plans/ + snapshots/ + operations.sqlite
```

原始影像、Zarr、SQLite、运行目录和凭据不进入 Git。仓库只保留代码、测试、配置模板和压缩后的执行证据。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tooling\check_pipeline.py
```

PS-GRiTS 的 Codex 操作 skill 位于 [`.agents/skills/ps-grits-stand-downloads`](.agents/skills/ps-grits-stand-downloads)。
