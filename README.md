# PS-GRiTS：Planet 月度底图样地验证

按样地与月份检索 Planet Basemap，下载**完整 Quad**，直接写入保留原始坐标系和像元值的 Zarr；相邻样地共享同一个 Quad-month。研究 polygon 只用于选块和质量统计，不在云端裁剪影像。旧的 `download` 命令仍可获取裁剪 TIFF 或事件窗口 Scenes，但不是月度完整 Quad 的主流程。

## 先跑 W16 试点

本机已安装 `data_pipeline/PS-GRiTS/.venv`。在能读取 `PL_API_KEY` 的 PowerShell 中运行：

```powershell
$env:PL_API_KEY = [Environment]::GetEnvironmentVariable('PL_API_KEY', 'User')
$pilot = 'D:\Project\claude-demo\data_pipeline\PS-GRiTS\tooling\diagnostics\w16_quad_pipeline_20260918\run_w16_quad_pilot.ps1'
& $pilot            # 仅规划、预览
& $pilot -Execute   # 下载 2025-12 至 2026-02 的完整 Quad 并写入 Zarr
```

已完成的 W16/007360 首批结果：三个月均为 Quad `572-1019`，影像源文件合计 **59.6 MB**；原生 CRS 为 **EPSG:3857**，每月 **4096×4096、4 波段**。研究 polygon 的影像覆盖率均为 100%，影像及已取得的附件共 **5 个组件**均通过像元校验，输出目录没有新 TIFF。当前 Zarr 约 **119.8 MB**；无损像元和掩膜不保证比源 GeoTIFF 小。结果位于 `D:\PlanetScope_plot_validation\W16_007360_quad_zarr`。

**直取影像不包含独立 UDM2。** 单月 Orders 试点已为 **2025-12** 补齐 UDM2，该月样地云量为 **0%**；2026-01 和 2026-02 尚未取得 UDM2，质量表的云量为空，状态为 `missing_image_or_udm2`。空值不是 0% 云量。质量表见 `qa/monthly_quality_2025-12_2026-02.csv`。

## 快速查看 Zarr

Zarr 是主数据，不需要解压或转存 TIFF。Global Monthly 是 Visual Basemap，`band_1/2/3` 按 R/G/B 显示，`band_4` 是 Alpha；用仓库自带的预览命令可把指定月份写成临时 PNG。PNG 只用于查看，不是归档数据：

```powershell
$py = 'D:\Project\claude-demo\data_pipeline\PS-GRiTS\.venv\Scripts\python.exe'
$store = 'D:\PlanetScope_plot_validation\W16_007360_quad_zarr\cubes\431b62a0-eaf9-45e7-acf1-d58278176d52\6ab18a00eac0d1c05678\b28eb4b98ec8ff08\572-1019\2025.zarr'
& $py tooling\preview_zarr.py --store $store --month 2025-12 `
  --output D:\PlanetScope_plot_validation\W16_007360_quad_zarr\qa\quicklook_2025-12.png
```

默认不做拉伸，保留 Visual Basemap 的 8-bit 显示值；仅在查看分析型产品时才考虑 `--stretch percentile`。

在 Python 中可直接用 `zarr.open_group(store, mode="r")` 读取 `image/band_1` 至 `image/band_4`，`time` 数组给出月份索引。Zarr v3 不一定能被 QGIS 直接打开；需要空间叠加时，建议在内存中读取样地窗口后再生成临时显示文件。

当前三个月试点使用 Blosc/Zstd 无损编码。影像和掩膜按两年年度时间轴展开后，未压缩逻辑大小约 **3.22 GB**，实际影像 Zarr 约 **116.8 MB**，约为 **27.6:1**；只按三个已填充月份计算约 **3.45:1**。Planet 源 GeoTIFF 本身已经压缩，且 Zarr 还保存掩膜、时间轴和元数据，因此与源影像文件的 59.6 MB 相比，完整 cubes 约 119.8 MB（约 2.0 倍）并不表示无损编码失效。

## 通用流程

1. `catalog` 按 WGS84 AOI 和时间窗生成候选清单，不提交订单。检查 `candidates.csv`、`month_coverage.csv`，把需要的行设为 `selected=true`。
2. `quad-plan` 把 AOI 与 Quad 相交，按 `(mosaic_id, quad_id)` 去重，保留每个样地与月份的映射；多个样地可共享同一源影像。
3. `quad-fetch` 将多个**月份作为本地批次**并发获取完整 Quad。默认两条下载流；每个 TIFF 只暂存在内存中，写入无损 Zarr 后释放。沿用同一输出目录重跑会跳过已完成的 Quad-month；新增月份填入对应年度时间槽。
4. `quad-audit` 在原始研究 polygon 内统计影像覆盖和可用的 UDM2 质量；`quad-verify` 重读 Zarr，对照写入时的像元哈希。

核心命令如下；`$candidates` 指向已审核的 catalog 快照：

```powershell
$exe = 'D:\Project\claude-demo\data_pipeline\PS-GRiTS\.venv\Scripts\psgrits.exe'
$cfg = 'D:\Project\claude-demo\data_pipeline\PS-GRiTS\config\w16_007360'
$out = 'D:\PlanetScope_plot_validation\W16_007360_quad_zarr'
$candidates = 'D:\PlanetScope_plot_validation\W16_007360\searches\20260918T014628Z_2408865f\candidates.csv'

& $exe quad-plan --candidates $candidates --aois "$cfg\download_aois.geojson" `
  --series-id '431b62a0-eaf9-45e7-acf1-d58278176d52' `
  --month-from 2025-12 --month-through 2026-02 --output $out
& $exe quad-fetch --plan "$out\plans\quad_plan.json" --output $out --execute
& $exe quad-audit --plan "$out\plans\quad_plan.json" `
  --research-polygons "$cfg\research_polygon.geojson" --output $out `
  --report "$out\qa\monthly_quality.csv"
& $exe quad-verify --output $out --report "$out\qa\pixel_integrity.json"
```

`quad-fetch` 默认只处理计划中的第一个本地批次；较长时间段可提高 `--max-batches`，并在小批量验证后调整 `--workers`。需要重新抓取已存影像时，同时使用 `quad-plan --include-archived` 和 `quad-fetch --refresh`。Zarr 以原始 CRS、仿射变换和波段布局分组；源哈希、元数据与样地成员关系单独保存。[完整设计及限制](docs/PlanetScope_quad_direct_zarr_plan_v6_20260918.md)。

## Basemap Orders 的边界

| 同一个 Basemap 订单 | Planet 限制 | 对本流程的含义 |
| --- | --- | --- |
| `products` | **只能有一个 Mosaic** | 不同月份不能共单；W16 三个月共单已被 Planet 以 HTTP 400 拒绝 |
| 该 Mosaic 的 `quad_ids`，不使用 merge | **最多 500 个 Quad** | 同月相邻样地可按 Quad 去重后合单 |
| 使用 merge | 约 **25 个 Quad**，且受 425 百万像元限制 | merge 只支持 geometry 请求，不支持 `quad_ids` |

这些规则来自本账户的实际 400 响应、[Planet Basemap 规格](https://docs.planet.com/data/imagery/basemaps/)和[Orders 工具说明](https://docs.planet.com/develop/apis/orders/tools/)。当前多月提速来自 Basemaps API 的**并发直取**，不是一个多月订单。[Basemaps API](https://docs.planet.com/develop/apis/basemaps/)适合按 Mosaic/Quad ID 访问完整影像。

若需要 UDM2，使用 `quad-plan --batch-months 1 --include-archived` 生成**每月一个 Mosaic 产品**的计划，再用 `quad-run --plan ... --max-batches 1 --execute` 小批量验证附件交付；一个 Mosaic 可以包含多个 Quad。`quad-run` 会拒绝多 Mosaic 订单。历史 Global Monthly 可能缺少 UDM2，此时保留云量未知状态。旧的裁剪 TIFF 工作流见 `psgrits download --help`，不要把裁剪结果当作完整 Quad。

API key 通过进程环境变量 `PL_API_KEY` 提供；不要写入项目、命令参数或聊天。输入是 `download_aois.geojson`（WGS84 选块范围）、`research_polygon.geojson`（原样地边界）和时间窗/候选 CSV。W16 的原始样地约 12.6 ha，选块 AOI 是以质心为中心的 4 km 正方形；完整 Quad 比 AOI 大，读取时再按样地提取。
