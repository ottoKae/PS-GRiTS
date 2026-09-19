# PS-GRiTS

按样地和月份检索 Planet Basemap，下载完整 Quad，在内存中解码后直接写入原生格网的 Zarr。同一个 Quad 内的样地共享影像；保留像元值、掩膜和来源记录，支持逐月追加、历史补齐与版本追踪。

```text
样地 + 时间窗口 → catalog → Quad 去重 → 并发下载 → 年度 Zarr → 样地提取 / 质量审计
```

## 安装

需要 Python 3.12+。在本仓库目录运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[quad]"
$exe = '.\.venv\Scripts\psgrits.exe'
$env:PL_API_KEY = [Environment]::GetEnvironmentVariable('PL_API_KEY', 'User')
& $exe series
```

最后两行读取已保存在 Windows 用户环境中的 API key，并列出账户可访问的系列。其他系统直接设置进程环境变量 `PL_API_KEY`；密钥不要写入仓库。

## 下载

输入是 WGS84 AOI GeoJSON 和时间窗口 CSV；格式参考 [W16 配置](config/w16_007360)。研究地块用于判读和统计，AOI 用于选择覆盖它的完整 Quad。

```powershell
$cfg = '.\config\w16_007360'
$out = 'D:\PlanetScope_plot_validation\W16_007360_quad_zarr'
$series = '431b62a0-eaf9-45e7-acf1-d58278176d52'  # Global Monthly，以账户权限为准

& $exe catalog --aois "$cfg\download_aois.geojson" --windows "$cfg\time_windows.csv" `
  --series-id $series --select-all --output $out
```

`catalog` 只检索；此例选中时间窗内全部候选，不按云量排除。检查输出的 `month_coverage.csv` 和 `candidates.csv`，将下面的路径替换为本次候选文件：

```powershell
$candidates = 'D:\PlanetScope_plot_validation\W16_007360_quad_zarr\searches\本次检索目录\candidates.csv'
& $exe quad-plan --candidates $candidates --aois "$cfg\download_aois.geojson" `
  --series-id $series --output $out
& $exe quad-fetch --plan "$out\plans\quad_plan.json" --output $out --max-batches 1
# 确认预览后下载首批；处理更多批次时调整 --max-batches
& $exe quad-fetch --plan "$out\plans\quad_plan.json" --output $out --max-batches 1 --execute
& $exe quad-status --output $out
```

按 `(mosaic_id, quad_id)` 去重，默认两个下载线程。沿用同一计划和输出目录重跑会跳过已完成影像。每个年度库有 12 个固定月份槽位；缺月可后补，是否已入库以 `operations.sqlite` 为准，不能把未写入的零值当作真实观测。

多 Quad 任务需调整本地批次上限：例如 24 Quad、每批 3 个月，在 `quad-plan` 加 `--batch-months 3 --max-quad-months 72`。默认上限为 12 个 Quad-month，这个值不是账户配额。

**多月批次由本地调度。** `quad-fetch` 通过 Basemaps API 直接获取影像，不创建多月订单。若用 `quad-run` 获取订单附件，每单只能有 **一个 Mosaic**；无 merge 时可含该 Mosaic 的 **最多 500 个 Quad**。不同月份不能共单；先用 `quad-plan --batch-months 1 --include-archived` 单独规划附件订单。[Planet 规格](https://docs.planet.com/data/imagery/basemaps/)

## 查看与核验

[预览工具](tooling/preview_zarr.py)读取 Visual Basemap 的 `uint8` RGBA：**band 1/2/3 = R/G/B，band 4 = Alpha**。默认不做拉伸或 Gamma 调整。

```powershell
$store = Join-Path $out '替换为 quad-status 列出的 store_path'
.\.venv\Scripts\python.exe tooling\preview_zarr.py --store $store --month 2025-12 `
  --stretch none --max-size 4096 --output "$out\qa\quicklook_2025-12.png"
& $exe quad-verify --output $out --report "$out\qa\pixel_integrity.json"
& $exe quad-audit --plan "$out\plans\quad_plan.json" --research-polygons "$cfg\research_polygon.geojson" `
  --output $out --report "$out\qa\monthly_quality.csv"
```

预览默认最大边长 1024，设置 4096 保留本批 Quad 原始尺寸。`quad-verify` 重读已提交组件的窗口，与写入时保存的像元哈希比较。直接下载影像不附带 UDM2；质量表缺失云量时保留未知状态，**Alpha 覆盖率不是云量**。

## 存储与开发

`cubes/` 保存年度像元立方体，每个波段和掩膜均为 `(time, y, x)`；`provenance/` 保存来源与校验记录，修订数据另存 `revisions/`。原始 TIFF 只在内存中过渡。新建 Visual RGB 数组采用 Delta + Zstd level 3 无损编码，默认块大小 `(1, 512, 512)`；已有库不会自动重压缩。

本机 24 Quad 数据位于 `D:\PlanetScope_plot_validation\FC001_phase1_5quad_zarr`。空间块、逐月影像数量、体积和压缩实测见 [数据与存储说明](docs/storage.md)。无损指保留解码后的像元及掩膜，体积不保证小于 Planet 的 JPEG 压缩 TIFF。

```powershell
.\.venv\Scripts\python.exe tooling\check_pipeline.py
```

上述离线检查覆盖像元一致性、补月、重跑、修订、校验失败与无拉伸预览，无需 API 或生产数据。运行产物与本机实验脚本不纳入版本控制；`src/psgrits/` 保留下载、入库和审计逻辑。事件窗口 Scenes 及旧裁剪下载仍可通过 `psgrits download --help` 使用。
