# Scenes 格网时序库运行指南

更新：2026-09-26。已实现冻结原件快照、固定格网、分块 Zarr、不可变提交、Parquet 点/窗口/邻域查询，并增加区域格网准入、下载后可选自动建库及地块面积基础函数。本页描述当前代码；完整设计和后续验收见 [设计文档](scenes_gridded_zarr_design.md)，本轮结果见 [执行记录](evidence/scenes_grid_workflow_execution_20260926.md)。实现遵循 Ponytail，复用现有依赖，不增加下载器或分布式运行框架。

## 前提与验收范围

安装 `.[quad,scenes]`。输入是已有 `scene-plan → scene-fetch` 归档，必须有完整的已验证来源、冻结计划和已发布七表 Parquet 快照。派生命令只访问本地数据，不需要 Planet token，不提交新订单。

代码接受 `sr8`、`sr4`、`visual` 原件 profile，SR8/SR4 要求 uint16 Ortho 影像及 8 波段 uint8 UDM，Visual 要求 3 波段 uint8。2026-09-26 已完成东部 DRC 三景历史 SR8、两日期、12 个 Zarr 切片的真实验收：完整像元/掩膜、同日多景、邻域、Xarray、双输出与分步恢复均通过，另记录本机查询基线。SR4/Visual、真实跨期配准及分类/统计面积精度仍需独立验收，见 [真实下载回执](evidence/scenes_drc_real_validation_20260926.md)。

## 同时保存或分步处理

| 方式 | 命令 | 结果 |
| --- | --- | --- |
| 只下载原件 | `scene-fetch` | 保留完整单景 TIFF/UDM/XML/JSON 与原件索引 |
| 下载后同时保留两种成果 | `scene-fetch --cube-output ...` | 本批原件提交后自动生成独立格网 Zarr；原件继续保留 |
| 原件与建库分开运行 | `scene-cube-plan → scene-cube-build` | 消费已有已验证 TIFF，不需要 token、不重复下单 |

“同时”是同一命令的两个可恢复阶段：先下载核验并提交 TIFF，再建立 Zarr。它不是跨网络、TIFF 和 Zarr 的原子事务。Zarr 失败会明确报错并保留本批原件；重复同一命令先恢复本批 Zarr，不跳到下一批订单。没有自动删除原件的 Zarr-only 模式。

在现有冻结下载计划上启用双输出，示例中的变量需替换为实际目录/计划，EPSG 按研究区选择：

```powershell
$exe = (Resolve-Path '.\.venv\Scripts\psgrits.exe').Path
$sourceRoot = '替换为 Scenes 原件归档目录'
$sourcePlan = '替换为 scene-plan 生成的 plan.json 路径'
$cubeRoot = 'local-data/PSScene_grid'

# 预览会先检查格网、依赖、目录与磁盘余量，不下单、不写 cube。
& $exe scene-fetch --plan $sourcePlan --output $sourceRoot --max-items 2 `
  --cube-output $cubeRoot --utm-epsg 32717 --resolution 3 --tile-size 2048 `
  --chunk-size 512 --budget-gib 16 --min-free-gib 10

# 执行这一批；中断后保持参数重复运行。
& $exe scene-fetch --plan $sourcePlan --output $sourceRoot --max-items 2 `
  --cube-output $cubeRoot --utm-epsg 32717 --resolution 3 --tile-size 2048 `
  --chunk-size 512 --budget-gib 16 --min-free-gib 10 --execute
```

`--output` 是原件归档，`--cube-output` 是独立且互不嵌套的派生目录。原件下载预算继续使用 `scene-plan` 的冻结预算；此处 `--budget-gib`、`--max-slices`、`--min-free-gib` 用于**每批派生计划**，不是整个归档的累积容量上限。`--max-slices` 在此是规划上限，超限会失败，不能靠它默默截断本批结果。上层 `executed` 描述下载动作，`cube.executed` 描述建库动作，两者应分别查看。

衔接状态保存在 `<cube-root>/workflows/<workflow_id>.json`，绑定源归档/计划、格网、软件及预算并校验内容哈希。新批次分别冻结完整建库集合与当时缺失的下载子集；预览的 `cube.batch_scene_ids` 是前者，`cube.download_scene_ids` 是后者，顶层 `scene_ids` 描述当前下载动作。混合已有/缺失原件时，只订购缺失子集，重试保持该订单身份。旧下载 checkpoint 没有子集字段时，继续原订单的完整批次身份。

每次成功处理一批；再次运行处理下一批，直到 `complete=true`。其他未下载批次不阻止本批建库；已有 verified TIFF 可直接补建 Zarr。恢复时保持输出目录和配置不变；修改配置属于新工作流，可能重新遍历原计划的已下载观测，但不会把它们当成新下载需求。

## 冻结计划与执行

```powershell
$exe = (Resolve-Path '.\.venv\Scripts\psgrits.exe').Path
$sourceRoot = '替换为现存 Scenes 原件归档目录'
$sourcePlanId = '替换为该原件归档的 source plan ID'
$cubeRoot = 'local-data/PSScene_grid'

# 示例使用南半球 UTM 17 区；请按研究区明确选择 EPSG。
$created = & $exe scene-cube-plan --source-root $sourceRoot --source-plan-id $sourcePlanId `
  --output $cubeRoot --utm-epsg 32717 --resolution 3 --tile-size 2048 `
  --chunk-size 512 --budget-gib 16 --min-free-gib 10 | ConvertFrom-Json
$plan = $created.plan

# 不带 --execute 只预览；先构建冻结计划前 2 个切片。
& $exe scene-cube-build --plan $plan --source-root $sourceRoot --output $cubeRoot --max-slices 2
& $exe scene-cube-build --plan $plan --source-root $sourceRoot --output $cubeRoot --max-slices 2 --execute
& $exe scene-cube-status --output $cubeRoot
& $exe scene-cube-verify --output $cubeRoot --report "$cubeRoot\verify.json"
```

`--max-slices N` 是计划前缀，包含已提交项；不写该参数则处理全部切片。规划阶段的 `--max-slices` 是总切片上限，默认 10000。`--budget-gib` 限制该计划派生输出，规划估算与执行检查共同约束；`--min-free-gib` 是磁盘余量。创建计划会冻结当时源快照；也可用 `--snapshot <generation>` 指定旧快照。源计划选中的观测未完成下载、缺少文件或时间时明确报错。

UTM 默认分辨率 3 m、tile 为 2048²、chunk 为 512²，原点固定为 `[0,0]`。AOI 用来选公共 tile，改变 AOI 不重新移动格网原点。2048/512 是初始参数，尚未证明对所有点查询或分类任务最优。

UTM 为主分析格网，Quad 为显式选择的独立对照产品；当前核心为 6144 m、没有持久化 halo。`read_window` 读取一个 tile 内的窗口，`read_neighborhood` 可按需拼接同观测相邻 tile。真实配准及剩余科学验收见 [执行顺序](scenes_gridded_zarr_design.md#111-已完成基线与下一轮顺序)。

三种目标选一：

| 参数 | 意义 |
| --- | --- |
| `--utm-epsg 326xx/327xx` | 固定区域 UTM 家族，结合 `--resolution`、`--tile-size` |
| `--grid .\grid.json` | JSON 包含 `kind: "explicit"`、`crs`、六项 `transform: [a,b,c,d,e,f]`、`width`、`height` |
| `--basemap-root <目录> --basemap-representation-id <完整 ID>` | 完整核验该 Basemap 记录，再复制实际 CRS、affine、宽高；不能只给 Quad ID |

明确格网须 north-up，拒绝旋转或翻转目标。首期不自动跨 UTM 区拼接，不自动处理跨日期线 AOI；UTM 请求拒绝纬度超出 −80°..84°。仅接受自包含 GeoTIFF；未被归档身份绑定的外部 `.msk`/`.aux` 不能参与派生。

新计划采用 schema 2，核验完整 AOI 与所选 UTM 经度带、南北半球和适用域；尚无分区规则的 Norway/Svalbard 例外区域明确拒绝。格网用途、固定归属合同、有限尺度采样与源/目标相位摘要随计划保存。旧 schema 1 仍按旧合同读取，不自动补认证。`--grid` 的 geobox 标为 experimental，手填 `basemap_reference` 会被拒绝；真实 Quad 必须使用专用 Basemap 参数完成核验。EPSG:3857 的投影像元面积不能直接解释为地面面积。

预检中的坐标变换操作描述属于 AOI 的 pyproj 变换，源影像实际重采样仍由 GDAL 执行；有限尺度采样不是全区域误差上界，也不证明真实影像配准精度。Python `build_cube_plan(..., observation_ids=[...])` 支持指定本计划当前快照内已核验的观测子集，下载衔接使用此接口；普通 CLI 独立规划默认仍要求原计划所选来源已完整下载。

## 点与窗口读取

先通过 `scene-cube-status` 或 `slices.parquet` 选择实际 `cube_product_id` 和 `target_grid_id`。时间统一为带时区的 **`[start,end)`**，包括起点、排除终点；同日多景全部保留。

```powershell
& $exe scene-cube-point --output $cubeRoot --product-id $productId --grid-id $gridId `
  --start '2025-01-01T00:00:00Z' --end '2025-02-01T00:00:00Z' `
  --x -79.0 --y -1.0 --point-crs EPSG:4326 --bands 6 4 2 --quality-policy clear-only
```

坐标、日期和波段应改为所选产品实际范围；SR8 自然色是 6/4/2。可增加 `--snapshot <cube generation>` 固定旧索引。CLI 返回 DN、有效性、来源观测 ID 与采集时间，无效样本为 JSON `null`。

```python
from pathlib import Path
from psgrits.scene_cube_reader import CubeReader

# 一个实例固定一个 generation；省略 snapshot 时，在打开时固定 CURRENT。
reader = CubeReader(Path(r"local-data/PSScene_grid"))
query = dict(
    cube_product_id="替换为完整产品 ID",
    target_grid_id="替换为完整目标格网 ID",
    start="2025-01-01T00:00:00Z", end="2025-02-01T00:00:00Z",
)
patch = reader.read_window(
    **query, window=(0, 0, 64, 64), bands=[6, 4, 2],
    quality_policy="clear-only", max_bytes=256 << 20,
)
points = reader.read_points(
    **query, points=[(-79.0, -1.0), (-79.0001, -1.0001)],
    point_crs="EPSG:4326", bands=[6, 4, 2], quality_policy="observed",
    max_bytes=256 << 20,
)
```

窗口为 `(col,row,width,height)`，必须在一个目标 tile 内。`values` 是 NumPy MaskedArray；窗口结果形状为 `(observation,band,y,x)`，点结果为 `(observation,band,point)`。同时返回 `band_valid`、`quality_known`、`clear`、`observation_ids`、`acquired_utc`、来源记录、格网和快照哈希。批量点按空间 chunk 合并读取。`max_bytes` 限制结果与显式工作数组估算，不能将它解释为整个 Python/GDAL/Zarr 进程的峰值内存保证。

`clear-only` 要求影像有效且质量已知、晴空；`observed` 只使用影像有效性，允许读到云等非晴空像元。缺少 UDM 或质量未知时，前者全部掩蔽，后者仍可取到有效影像值。原始 TIFF 的 `read_scene_timeseries()` 对应第二种策略名为 `valid-only`，两套接口名称目前不同。

Python 查询还可传 `source_plan_id`、`plot_id`，二者按同一条归属关系匹配。默认 `max_records=10000`，可明确调大；超限须缩小时间范围或调整上限。读取逐观测打开切片，空查询返回 `dtype=None`、`grid=None`。同一 Scene 存在多个来源修订且查询未明确选择时会报错，需传 `observation_ids=[...]`；不会自动把修订当作额外独立采集，也不会静默挑选最新版本。

## 邻域读取与面积基础

```python
neighborhood = reader.read_neighborhood(
    **query, window=(0, 0, 64, 64), halo_pixels=16, bands=[6, 4, 2],
    quality_policy="clear-only", max_bytes=256 << 20,
)
# values 空间尺寸为 96×96；core_window=(16,16,64,64)。
```

该接口仅对能证明完整家族身份的 UTM tile 开放，explicit geobox 拒绝。邻居严格匹配产品、家族、来源观测与修订，不跨日期补边、不跨投影带隐式 warp；缺失邻居在 `neighbor_status` 中明确列出，像元有效性为 false。质量未知独立保存，`observed` 仍可读取其有效 DN。`grid` 描述扩展窗口，`central_grid` 保留中心 tile；面积和默认模型输出只取核心。若相邻 tile 尚未入库，读取不会自动下载/建库，需另以现有原件规划所需核心 tile。

`scene_area.area_weights()` 对已显式投影到格网 CRS 的 AOI 与像元做相交，返回 WGS84 椭球水平面积和分数覆盖；`summarize_class_areas()` 汇总一次观测的互斥整数类别。二者不修改库、不执行分类模型：

```python
from psgrits.scene_area import area_weights, summarize_class_areas

# aoi_in_grid_crs 为已经过明确投影的 Polygon/GeoJSON。
# classes 是与 patch 空间窗口同形状的分类结果，0 可以是合法类别。
weights = area_weights(patch["grid"], aoi_in_grid_crs,
                       geometry_crs=patch["grid"]["crs"], window=patch["window"])
valid = ~patch["values"].mask[0].any(axis=0)  # 一次观测，所有请求波段满足 QA。
areas = summarize_class_areas(weights, classes, analysis_valid=valid, class_values=[0, 1, 2])
```

当前面积函数限 WGS84/UTM 或 EPSG:3857，完整 UTM AOI 越出本带适用域会拒绝，即使传入 `owned_geometry` 也不会自动拆分。几何边按输入投影中的直线解释，默认每 1 m 加密后求椭球面积，需按项目容差检查收敛。默认最多 262144 个窗口像元、1000000 个加密顶点；大任务显式分窗口。可传同 CRS 的 `owned_geometry` 裁切唯一归属，但 `ownership_applied=true` 只表示应用了该几何，不证明各区域已互斥验证。

返回完整 AOI 的 requested、valid、unknown、各类别及 unclassified-valid 面积；窗口外和无有效观测部分保留在总分母。不要把多个窗口的完整 AOI 分母相加，也不要把多日期面积相加当成土地面积。掩码中的未知有效性按 false；分类结果被掩蔽或不在类别列表时计入 unclassified-valid。地图面积不等于地形表面积，也不等于基于独立概率样本的误差校正估计。算法依据 [pyproj Geod](https://pyproj4.github.io/pyproj/stable/api/geod.html) 和 [Shapely segmentize](https://shapely.readthedocs.io/en/stable/reference/shapely.segmentize.html)。

## 存储、单位与恢复

```text
<cube-root>/
  scene-cube.json
  scene-cube.sqlite
  plans/<plan_id>/plan.json
  cubes/<product_id前16位>/<grid_id前16位>/<完整slice_id>.zarr/
    zarr.json
    metadata.json
    image/  band_valid/  udm/  quality_known/  clear/
    observation/  acquired_utc/  band/  udm_band/  x/  y/  spatial_ref/
  index/CURRENT.json
  index/snapshots/<generation>/slices.parquet
  index/snapshots/<generation>/manifest.json
  index/snapshots/<generation>/manifest.sha256
  .staging/<slice_id>.zarr/
```

一个 store 只保存一个来源观测×tile；`image` 为 `(1,B,H,W)`，chunk 为 `(1,1,C,C)`。跨时间由索引和 reader 组织，不能直接将 `cubes/` 父目录传给 `open_zarr()`。SR8、SR4、Visual，不同仪器/格网/波段单位或处理策略由产品身份隔离。

来源 snapshot/hash 冻结在计划中；完整源资产 SHA、实际 TIFF header、scale/offset/unit、质量解释和软件版本保存在计划及切片 `metadata.json`。当前保存和返回 **raw DN**，不自动乘 0.0001，也不默认宣称 TIFF 的 scale=1 是真实反射率尺度。无损压缩保留派生像元；nearest 重投影本身仍是采样操作。

Zarr 使用 v3 维度名、像元中心坐标和明确 UTC 时间；完整来源 observation ID 在记录与元数据中，单 store 的 `observation` 坐标槽为 0。已用 Xarray 2026.7.0 对合成 SR8 和真实 DRC 的 12 个 store 完成 raw/默认 CF 解码窗口回读，检查 DN、掩膜、坐标和 UTC；合法零值另有合成用例覆盖。调用 `xarray.open_zarr(store, chunks=None, consolidated=False)`；质量掩膜仍需显式应用，打开并不会自动过滤云。旁置 `metadata.json` 会触发 Zarr 非数组组件提示，不影响本次读取结果；此验收不代表完整 CF/GeoZarr 符合性或自动反射率解码。

写入按 staging → 全量读回/哈希 → 不可变最终目录 → SQLite 提交 → Parquet 快照发布执行。重跑相同计划会复用完整切片，恢复已改名但尚未登记的切片；未完成 tile 重建。软件版本改变须重新规划。索引发布中断可执行：

```powershell
& $exe scene-cube-index --output $cubeRoot
& $exe scene-cube-verify --output $cubeRoot --report "$cubeRoot\verify.json"
```

reader 固定并核验索引，对请求 chunks 检查完整性；已声明块丢失不能冒充 fill 值。完整 verifier 检查所有存储文件、解码窗口、CURRENT/Parquet，并核对索引与账本的切片集合及元数据 SHA；索引损坏或落后不能报告验收通过。已发布 store 损坏会明确报错；首期在新的派生输出根重建，不覆盖旧快照引用的文件。

本实现是分析数据基础。分数覆盖和椭球地图面积已有离线验证及真实格网计算闭合检查；本机小样本查询基线见真实下载回执。真实配准误差、分类精度、统计误差校正面积、全球跨区拼接及时间合成仍属于 [后续验收](scenes_grid_downstream_review.md)，没有自动获得这些结论。
