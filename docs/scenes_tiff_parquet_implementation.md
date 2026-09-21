# PSScene 原始 TIFF＋Parquet 归档实现方案

日期：2026-09-21，审查修订 v3。状态：前三个本地阶段已通过离线验收；随后冻结并完成了 W16 的 8 景真实 canary。实现沿用原始 TIFF＋SQLite 运行账本＋Parquet 查询快照架构，默认 8 波段 SR＋UDM2，并已落地计划级选景与计数、订单实例留档、transform 编码和 Scenes 接收护栏。真实 canary 的范围、预算、恢复过程和验收结果见 `docs/evidence/scenes_canary_execution_20260921.md`；该小批次结论不等于大规模生产验收，也不改变既有 B0/Smonth 的使用结论。

## 1. 目标与默认选择

增加与现有 Basemap 并存的 Scenes 流程：按地块和事件窗口检索，按 Scene 和产品去重，批量下单，将交付 TIFF 原样保存，用 Parquet 查询，用 SQLite 维护运行状态。无需先转换 Zarr，就能读取样地窗口、显示影像、计算指数和提取模型输入。

首版默认 **`PSScene / analytic_8b_sr_udm2`（8 波段 SR＋UDM2）**；4 波段 `analytic_sr_udm2` 和 `visual` 仅在任务中显式选择。当前命令只保存完整 Scene，不按云量排除。共享 AOI 裁剪保留为后续能力；实现时完整景和裁剪件必须具有不同处理身份。下载影像不是自动认可该影像无云或适合模型。

默认任务配置契约如下，实际执行前还需补齐地块、时间窗口、输出根与独立接收预算：

```json
{
  "item_type": "PSScene",
  "profile": "sr8",
  "product_bundle": "analytic_8b_sr_udm2",
  "required_asset_types": [
    "ortho_analytic_8b_sr", "ortho_udm2", "ortho_analytic_8b_xml"
  ],
  "quality_required": true,
  "fallback_profile": null,
  "extent_mode": "full_scene",
  "cloud_filter": null,
  "delivery_mode": "individual_files",
  "radiometric_transform": "none",
  "spatial_transform": "none"
}
```

8 波段由 SuperDove 提供，历史可用性不能覆盖完整的 2016—2026 时段。保留原请求起止时间，逐项记录 `profile_unavailable`、`missing_udm2`、`permission_denied` 或 `no_catalog_match`；不缩短日期来掩盖缺失，不自动改为 SR4，不用补零伪造额外波段。约 2020 年 3 月是官方列出的早期 SuperDove 可用时间，不是每个样地的保证起始日，最终以目录资产为准。[传感器与历史说明](https://docs.planet.com/data/imagery/planetscope/)

- TIFF：保存 Planet 本次交付字节，不重新编码、不改变波段、不新增重投影，不另存一份同内容 TIFF。
- JSON/XML：保存来源说明、订单请求、manifest 和栅格完整头信息；Parquet 不替代原始元数据。
- Parquet：面向人和分析程序的可重建查询快照。
- SQLite：唯一的可变运行账本，记录下载尝试、校验和活动版本；沿用已有持久流量预算机制。
- PNG、指数及对齐结果：按需生成的派生结果，与原始文件区分。

TIFF 不一定是 COG。读取实际布局并记录；不因为扩展名为 `.tif` 就标成 COG。如果以后需要创建 COG、金字塔或修改压缩，输出到派生目录，保留与原件的关系。

## 2. 与现有仓库的衔接

当前 `catalog` 支持 `source_kind=scenes`；`download --bundle` 支持 4/8 波段 SR，现有代码默认仍为 SR4，并采用每景、每个 AOI 一个裁剪订单，永久输出到 `downloads/<order_id>/`。本文规定的是待实现的新默认；不能把文档更新当作 CLI 已经修改。

本次扩展主要需要：

1. 修正 `core.py:catalog()` 固定检查 4 波段 SR 的逻辑，使新 Scenes 任务的检索、预检、下单统一默认 SR8＋UDM2。续跑读取冻结计划中的 profile，不用新默认覆盖旧 SR4 计划。
2. 新增按 Scene 复用的计划，保留多地块、多事件窗口引用，不用地块数量作为下载份数。
3. 新增批量 Scenes Orders 接入与 TIFF 归档；复用现有请求收据和校验思路，不能直接把旧 `fulfill()` 宣称为已经具备批量完整性与预算保护。
4. 增加索引导出、核验和 TIFF 窗口读取。

现有 Basemap 的 B0/Smonth、年度月槽和归档目录继续使用；Scenes 使用独立输出根、身份和数据表，避免把 `scene_id` 填进 `quad_id` 字段。

建议新增配置放在 `config/scenes/<job>/`；建议数据根为 `D:/PlanetScope_plot_validation/PSScene_archive`。这些是建议路径，不是已下载数据的位置。

## 3. 文件夹设计

```text
PSScene_archive/
  archive.json                         # archive_id、schema_version、创建时间
  operations.sqlite                    # Scenes 状态、版本、引用和提交账本
  resource_budget.sqlite               # 跨进程、重试累计的接收预算
  inputs/<input_id>/
    research_polygons.gpkg              # 冻结的研究地块
    download_aois.geojson               # 实际查询/裁剪范围，WGS84
    time_windows.csv
    product_config.json
    input_manifest.json                # 文件哈希、原 CRS、登记版本、来源路径
  searches/<search_id>/
    query.json
    pages/000001.json                   # 经敏感链接清理的 API 响应快照
    candidates.parquet
    candidates.csv                     # 可供人工选景
    window_status.parquet              # 包含零结果窗口
  plans/<plan_id>/
    plan.json                          # 候选快照引用、选景哈希、产品、批次和预算
    requested_assets.parquet           # 本计划冻结的预期资产/角色需求
    memberships.parquet                # 含 plan_id 的冻结选景关系
  orders/<request_hash>/
    request.json                       # 不可变的规范化请求内容
    submissions/<submission_id>.json   # 每次提交动作、原因、状态及 order_id
    deliveries/<order_id>/
      receipt.json                     # 本订单身份/状态，不存临时下载 token
      manifest.json                    # 本订单官方交付清单原文
      delivery_map.parquet             # 本订单原路径 → 归档相对路径
  objects/<source_sha256前2位>/
    <source_sha256>.tif                 # 唯一的持久 TIFF 字节对象
    <另一source_sha256>.xml             # 官方 XML 原文
    <另一source_sha256>.json            # 官方 item metadata 原文
  provenance/assets/<asset_id>.json     # 逻辑资产身份、原文件名、头信息和来源
  provenance/observations/<obs_id>.json  # 已验收 image＋UDM2＋元数据组合
  incoming/<attempt_id>/
    asset.part                         # 与最终目录同磁盘，校验后原子改名
  index/
    CURRENT.json                       # 原子切换的已发布快照指针
    snapshots/<generation>/
      snapshot.json                    # archive 范围、plan_ids、表 SHA、提交水位
      scenes.parquet
      assets.parquet
      observations.parquet
      bands.parquet
      memberships.parquet
      windows.parquet
      quality.parquet
  derived/
    previews/<render_config_hash>/...
    aligned/<grid_id>/<processing_id>/...
  qa/<report_id>/
    summary.json
    missing_assets.parquet
    integrity.parquet
```

采用短的内容寻址路径，避免“Scene ID＋处理哈希＋来源哈希＋原文件名”层层叠加超过 Windows 路径长度。完整 SHA256 保留在文件名中，原文件名、Scene ID、资产类型和采集年月由索引查询；重命名不会改变文件字节。执行前检查实际输出根下所有路径是否可用，不要求用户先修改系统长路径设置。

采集年月字段取实际 `acquired_utc`，不取下单日；未知日期保留待解析状态。修订元数据中的日期不触发物理文件搬迁。归档中不用日期作为资产定位的唯一依据。

不按 `plot_id` 或订单目录再复制 TIFF。样地 A、B、C 引用同一景时，索引中有三组关系，磁盘仍是一份资产。跨两个 Scene 的样地则保留两组关系。

物理对象按交付字节 SHA 去重，逻辑资产仍保留资产类型与处理身份：同景 SR4、SR8 可引用相同 UDM2 对象。扩展名由验证后的媒体类型确定，不能因原文件名不同生成第二份同字节 TIFF。不同逻辑资产可引用同一对象；磁盘总量按唯一对象路径统计，不直接对所有资产行求和。索引统一保存根目录相对路径，方便迁盘。

JSON/XML 并非都带 `planet/asset_type`。尤其 item metadata 没有这个标记时，应根据 manifest 的 item 身份与文件角色归类，不能归给“本订单第一个 Scene”。官方 manifest 的 annotations 与原路径是资产匹配依据，不依赖文件名猜测。[交付与 manifest 规范](https://docs.planet.com/develop/apis/orders/delivery/)

一个 `request_hash` 可以关联多个真实订单，但每个 `order_id` 的收据、manifest 和交付映射单独保存，不能用覆盖旧文件表示来源修订。`submissions/<submission_id>.json` 保存提交时间、准确请求体及其哈希、所属计划、提交原因、前次订单引用和已知的 `order_id`；POST 结果未知时保留未知状态。临时签名链接不进入这些持久记录。

## 4. 身份、版本与去重

```text
scene_key = (item_type, scene_id)
processing_id = SHA256(该资产实际生效的规范化处理配置)
logical_asset_key = (scene_key, asset_type, processing_id)
asset_id = SHA256(logical_asset_key + source_sha256)
observation_id = SHA256(scene_key + profile + observation_processing_id
                       + 必需角色对应的asset_id集合 + metadata_sha256)
```

输入、检索和计划身份各有用途：`input_id` 固定地块与时间窗输入，`search_id` 标识检索结果，`plan_id` 固定一次选景及执行决定。`plan.json` 用 `candidate_snapshot_id` 引用所用候选快照，并保存组成它的有序 `search_id + 候选文件SHA256` 清单；不隐式读取后来更新的检索结果。改变选景清单时新建计划，不能原地修改旧计划的分母。`plans/<plan_id>/` 中的成员关系和预期需求均不可变；运行进度从账本导出。

纯几何相交结果保留在检索快照中，可按输入/几何版本与来源 footprint 哈希复用。`selected`、`selection_reason` 和完成计数属于计划，必须带 `plan_id`；几何、质量结果和 TIFF 对象不必因此重算或复制。

`request_hash` 是规范化请求内容的指纹，不是订单 ID，也不假定 Planet 按它自动去重。`submission_id` 标识一次明确的提交动作，`order_id` 标识 Planet 创建的真实订单。多个计划可以引用同一订单；恢复原任务继续原提交和原订单。明确请求新的来源版本时，才在同一请求内容下建立新的提交实例，并保留其原因和旧订单引用；请求产品或处理参数改变则产生新的请求哈希。

处理配置包括：full/clip、裁剪几何哈希与 CRS、波段子集及顺序、harmonize、重投影、重采样、交付格式等。未使用的操作也应规范表达，保证相同配置有相同身份。订单完整处理链单独保存；资产身份只包含对该资产实际生效的操作，例如未作用于 UDM2 的光谱波段选择不能制造新的质量资产。无法证明处理等价时，不合并逻辑资产，但相同字节对象仍可共用。bundle/profile 保存在任务与 observation 中，不作为共享 UDM2 的唯一属性。

- 同来源、同处理配置、同字节：验证后复用。
- 同逻辑资产、新字节：新建版本；完成整个 observation 验收后切换活动组合，保留旧文件及引用。
- 来源元数据更新但影像字节相同：增加元数据快照，继续引用同一影像文件。
- clip 范围变化：新的 `processing_id`，不能覆盖原裁剪件。
- 全景可服务其内部的多个研究窗口；更大的 AOI 不能复用一个覆盖不足的裁剪件冒充完整。

同一天多景均保留 `scene_id` 和完整 UTC 时间；日期和月份都不是资产主键。修订的 image 与 UDM2 应记录实际来源快照和配对依据，不能因 Scene ID 相同就自动将新 image 与旧 UDM2 当成已验证组合。

**活动指针以 observation 为单位。** 默认 SR8 observation 必须包含已核验的 8 波段 SR、UDM2、XML 及交付 item metadata。按 `(scene_key, profile, observation_processing_id)` 唯一选择活动组合，在同一 SQLite 事务中发布。不能分别查询“最新 image”和“最新 UDM2”再拼成一个未验收组合。单个 image 已 verified 时可按 asset_id 显式读取，但默认模型/质量 resolver 只返回满足该 profile 契约的活动 observation。Visual 使用其自身的必需角色，不强求其标准包附带 UDM2。

## 5. 产品配置和下载分组

| 本地 profile | Bundle | 主影像资产 | 光谱顺序 | 质量资产策略 |
| --- | --- | --- | --- | --- |
| **`sr8`（默认）** | `analytic_8b_sr_udm2` | `ortho_analytic_8b_sr` | coastal_blue, blue, green_i, green, yellow, red, red_edge, nir | 必需 `ortho_udm2` 与 `ortho_analytic_8b_xml` |
| `sr4`（显式选择） | `analytic_sr_udm2` | `ortho_analytic_4b_sr` | blue, green, red, nir | 必需 `ortho_udm2` 与 `ortho_analytic_4b_xml` |
| `visual` | `visual` | `ortho_visual` | red, green, blue；实际 Alpha/掩膜单独读取 | 该包不保证带 UDM2 |

产品配置还应列出官方包附带的 XML 等必需交付件。预检验证具体资产权限，不能仅凭存在某个 Scene 或能访问 Basemap 判定可下载。[产品包](https://docs.planet.com/develop/apis/orders/product_bundles/)

历史记录缺 UDM2 时，将“指定包不可用”和“主影像资产不可用”分开。若未来启用 `quality_optional`，必须显式选择合法的可交付路径，例如对确实存在且有权限的 image 资产使用 Data API 激活下载；不能向 Orders 发送一个虚构的“去掉 UDM2 的 bundle”，也不能静默降级。[资产激活与下载](https://docs.planet.com/develop/apis/data/items/)

**目录发现与产品资格分两步。** 首先按 AOI 和时间完整检索 PSScene，不添加默认云量或资产过滤，保存所有候选与零结果窗口；随后根据响应中的资产/权限及必要的逐景资产查询，标记符合 SR8、缺失资产、无权限或尚待确认。这样 2016 年“有 Scene、无 SR8”不会被误写成“没有影像”。

如果增加服务端资产过滤查询，它只能生成补充的可下载候选，不能取代上述覆盖分母。AssetFilter 中多个资产名是 OR；要求同时存在 image 和 UDM2 时使用两个 AssetFilter 再做 AND。未完成权限查询的候选标记 unknown，不能当作有权限。[检索语义](https://docs.planet.com/develop/apis/data/item-search/)

下载计划先汇总全部事件窗口，再按唯一资产去重。订单按 `item_type + bundle + 相同处理链/共享 clip AOI` 分组，允许跨日期，不默认合成多景。首批可选 8–16 个唯一 Scene，正式批量大小根据实测字节、处理时间和权限确定；500 items 是官方单次订单上限，不能当作推荐首批规模。[Orders 限制](https://docs.planet.com/develop/apis/orders/)

首版使用非 zip 的独立文件交付，避免下载一个大压缩包后又占用一份解压空间。一个计划可复用既有资产；若 bundle 仍重复交付已有 UDM2，依据可靠的 manifest 哈希确认复用，避免再次拉取相同字节。

## 6. Parquet 表及字段

以下均为拟定 schema。所有表带 `schema_version`；可空值用真正的 null，不写空字符串、`-9999` 或伪造零。日期时间使用 Arrow `timestamp[us, tz=UTC]`；官方 ID、Scene ID 和 SHA 使用字符串，不能把官方地块 ID 与 sample_id 数字段互换。

### scenes.parquet：一行一个 Scene 的元数据版本

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `item_type`, `scene_id`, `scene_key` | string | 原始身份 |
| `metadata_sha256`, `metadata_relpath` | string | 元数据版本和原件位置 |
| `is_active_metadata` | bool | 本快照选择的元数据版本 |
| `acquired_utc`, `published_utc`, `updated_utc` | timestamp UTC | 拍摄、发布和更新；缺值为 null |
| `instrument`, `satellite_id`, `strip_id` | string nullable | 传感器与同轨条带关系 |
| `quality_category`, `publishing_stage` | string nullable | 官方质量/发布状态 |
| `ground_control`, `ground_lock` | bool nullable | 按实际官方字段分别保存，不相互假冒 |
| `scene_cloud_fraction` | float nullable | 规范到 0–1；记录原字段单位 |
| `available_assets`, `download_permissions` | list<string> | 本次目录快照的可用性/权限，不视为永久权限 |
| `geometry` | binary WKB | WGS84 经度/纬度 footprint |
| `bbox` | struct<xmin,ymin,xmax,ymax> | 空间筛选字段 |

含 geometry 的表按 GeoParquet 写入 `geo` metadata，显式指定 OGC:CRS84、WKB 及几何类型。只有一个叫 geometry 的 binary 列而无规范元数据，不能宣称是 GeoParquet。[GeoParquet 1.1](https://geoparquet.org/releases/v1.1.0/)

### assets.parquet：一行一个资产版本

| 字段组 | 字段 |
| --- | --- |
| 身份 | `asset_id`, `scene_key`, `asset_type`, `processing_id`, `source_sha256` |
| 引用与状态 | `referenced_by_active_observation`, `status`, `integrity_status`, `verified_utc`, `commit_id` |
| 文件 | `relative_path`, `original_filename`, `media_type`, `size_bytes`, `source_metadata_relpath` |
| 首次交付来源 | `first_order_id`, `first_request_hash`, `first_manifest_relpath`, `first_provider_path`, `provider_digest_algorithm`, `provider_digest` |
| 几何 | `grid_id`, `crs_epsg`, `crs_wkt`, `transform_encoding`, `transform`（list<float64>，6项）、`width`, `height`, `band_count` |
| TIFF 布局 | `is_tiled`, `block_shapes`, `compression`, `interleave`, `overview_factors`, `cog_validation_status` |
| 验证依据 | `header_relpath`, `header_sha256`, `validation_report_relpath` |

**transform 的编码固定为 Rasterio Affine 顺序：**

```text
transform_encoding = "affine_a_b_c_d_e_f"
transform = [a, b, c, d, e, f]
x = a * col + b * row + c
y = d * col + e * row + f
```

行列从 0 开始；上述整数 `(col, row)` 对应像元角点，像元中心使用 `(col + 0.5, row + 0.5)`。GDAL geotransform 的顺序为 `[c, a, b, f, d, e]`，必须显式转换，不能凭“有六个数”判定兼容，也不能丢弃旋转/剪切项 `b`、`d`。[Affine 定义](https://rasterio.readthedocs.io/en/stable/topics/georeferencing.html)、[像元中心与角点](https://rasterio.readthedocs.io/en/stable/api/rasterio.transform.html)

`grid_id` 从规范化 CRS、`transform_encoding`、完整六项 float64 和宽高计算；不只使用 EPSG，不先截断精度。TIFF 头解析、Parquet 导出/重建、窗口定位与 image–UDM2 格网检查共用同一编解码约定；编码缺失或未知时显式报错，不猜测。非栅格资产的 transform 及编码均为 null。

TIFF 原始 tags、band tags、颜色解释、mask flags 等完整保存在 `provenance/assets/<asset_id>.json`，Parquet 只抽取查询常用字段。`cog_validation_status` 使用 `unknown/pass/fail`，不能仅看 tiled 标签作结论。

资产行不设置单值 profile：同一 UDM2 可服务 SR4 和 SR8。`referenced_by_active_observation` 是快照导出时计算的引用标志，不是独立的最新文件选择机制。首次交付字段仅用于便利定位；完整的多订单来源记录在 SQLite 的 delivery 关联以及 `orders/<request_hash>/deliveries/<order_id>/delivery_map.parquet` 中，主键 `(request_hash, order_id, provider_path)`，外键指向 `asset_id`，同时关联 `submission_id`、本次官方摘要和源元数据快照。`first_manifest_relpath` 指向首次订单实例的 manifest，不指向请求级共用文件。

XML 和 item JSON 也能登记为非栅格资产，几何与 TIFF 字段为 null。未下载资产保存在计划及状态账本中；不得伪造带实际 SHA 的“已提交资产行”。

### observations.parquet：一行一个已验收的产品组合版本

```text
observation_id, scene_key, profile, observation_processing_id,
image_asset_id, quality_asset_id, xml_asset_id, metadata_asset_id,
acquired_utc, pairing_evidence_relpath,
is_active, integrity_status, committed_utc
```

默认 SR8 的四个角色引用均必需；配置中的三个 `required_asset_types` 对应 SR、UDM2、XML，第四个角色是另附的 item metadata JSON，不为它虚构 `planet/asset_type`。不同 profile 的可空规则来自产品配置。配对依据至少关联冻结请求、实际订单实例的交付 manifest、metadata 版本和空间一致性验收；复用资产要证明仍对应本次选择的来源，不能只看文件存在。原始来源的 metadata 与产品配置用于验证波段含义，TIFF 相同波段数不能替代这一检查。

这张表是增加的一项必要关联：resolver 固定 observation_id 后再取各文件路径，避免并发修订时混用版本。未齐备的产品组合只留在计划/账本中，不导出成已提交 observation。

### bands.parquet：一行一个资产波段

主键 `(asset_id, band_index)`；字段包括：

```text
band_index, band_name, common_name, dtype, nodata,
source_scale, source_offset, physical_scale, physical_offset, unit, scale_source,
description, colorinterp, mask_flags,
wavelength_center_nm, wavelength_width_nm
```

光谱参数缺失时为 null，不跨传感器复制常数。保留交付 DN；SR 的解释缩放、原始 GDAL scale/offset 和其来源分别记录，避免缩放两次。自动元数据不足时，从已验证产品 profile 补充语义，并记录依据。

### memberships.parquet：计划内样地/窗口与 Scene 的选景关系

一行一个 `(plan_id, input_id, plot_id, geometry_version, window_id, scene_key, profile, observation_processing_id)` 关系。主键同时包含计划与 profile，避免不同计划的选景状态或同景 SR4/SR8 请求互相覆盖。至少包括：

```text
plan_id, candidate_snapshot_id,
input_id, official_id, sample_id, plot_id, aoi_id, geometry_version,
window_id, event_id, scene_key, profile, observation_processing_id,
footprint_intersection_area_m2, requested_area_m2,
footprint_coverage_fraction, selected, selection_reason
```

几何面积在合适的投影中计算，不能在经纬度上直接平方求面积。这里的覆盖只是 footprint 覆盖；影像的实际有效像元覆盖另存 quality。入库后可以附带按 `asset_id + geometry_version + grid_id` 定位的像素窗口，grid 变化时重算。

同一输入与窗口可以出现在多个计划中。计划 A 选全部候选、计划 B 选其中一部分时，各自保留完整候选关系及 `selected=false` 的原因。两者共享候选几何和已核验资产，但任何选景查询或完成统计都先限定 `plan_id`；不能从整个归档已有多少文件反推本计划选了多少景。

### windows.parquet：按计划保留完整请求分母

每个 `(plan_id, input_id, window_id, plot_id, geometry_version, profile)` 保留一行：`candidate_snapshot_id, event_id, start_utc, end_exclusive_utc, catalog_scene_count, eligible_scene_count, selected_scene_count, required_asset_count, verified_asset_count, required_observation_count, committed_observation_count, status, reason`。地块输入日期结束日按 UTC 转成半开区间，不受机器本地时区影响。

`catalog_scene_count` 和 `eligible_scene_count` 来自本计划固定的候选快照，`selected_scene_count` 来自本计划选景关系。`required_*` 是本计划冻结的 expected 分母，包含必需元数据角色；`verified_asset_count` 与 `committed_observation_count` 只统计已满足这些需求的去重结果，含经核验复用的既有结果。同一需求有多个修订时只计一次。窗口内分别去重，计划总量重新取需求并集，不能直接相加共享同景的窗口计数。

分别计数 Scene、资产和已提交产品组合，不用三种单位混算完成率。状态区分零检索结果、无权限、包缺失、未选景、未处理、部分完成、完成。不因为某窗口没有候选就从表中消失；零个合格 SR8 或主动未选景的窗口不以“0/0”标记完成。`complete` 只表示本计划选定需求均满足，不代表全部目录候选已下载或整个窗口有充分无云覆盖；未选和不可用原因仍保留。

### quality.parquet：一行一个研究地块与明确资产配对

使用确定性的 `qa_id = SHA256(image_asset_id, quality_asset_id或明确的missing标记, input_id, plot_id, geometry_version, qa_config_hash)` 作主键，避免 SQL 可空联合唯一键产生重复行；Parquet 中缺 quality_asset_id 仍保存 null。同一配对的云量结果可被多个事件窗口引用，无须重复计算。

```text
qa_id, input_id, plot_id, geometry_version, image_asset_id,
image_committed, image_integrity_status,
quality_asset_id, udm2_present, udm_version, quality_reason,
requested_pixels, observed_pixels, classified_pixels,
valid_coverage_fraction, quality_coverage_fraction,
clear_fraction, cloud_fraction, shadow_fraction,
haze_fraction, snow_fraction, unusable_fraction,
confidence_summary, qa_method_version, computed_utc
```

固定分母：研究 polygon 在 image grid 上的全部请求像元，包括影像边界之外的请求区域；有效覆盖率用 observed/requested。云等类别比例用有有效分类的研究区像元作分母，并同时给出 classified/requested。零分母和缺 UDM2 均为 null，不能填零云量。栅格化的中心像元/all_touched 规则写进 `qa_config_hash`。

`observed_pixels` 按交付 footprint、nodata/掩膜等有效观测条件定义，不能先扣除云再称为覆盖率。`classified_pixels` 还要求对应 UDM2 有有效分类；置信阈值、边界处理和多波段异常规则均入 QA 配置。跨景地块/窗口的总覆盖需要对空间交集取并集，不能直接相加每景比例或平均云量。

完整保存 UDM2 的全部交付波段；不替换成单一二值掩膜。版本、类别标志与 UDM bitmask 分别解释；bitmask 不可简单加总为 mutually exclusive 类别。影像和 UDM2 的 CRS、transform、尺寸必须核对，不匹配时先记录，任何对齐产生的质量栅格属于派生结果。

UDM2.0 与 2.1 的霾类别不同，统一 `haze_fraction` 时记录两者映射；版本缺证据时使用 unknown，不只根据文件名或日期推定。全零的分类数据不自动解释为 clear。[UDM 版本与类别](https://docs.planet.com/data/imagery/udm/)

## 7. 为什么还保留 SQLite，以及怎样安全更新 Parquet

Parquet 很适合批量筛选，但不适合多个下载线程反复修改某一行。采用一个职责明确的分工：SQLite 负责变化，Parquet 负责发布后的读取。

1. 每个资产校验成功后，事务提交文件身份、来源与交付引用到 SQLite；所有必需角色就绪且配对通过后，再事务提交 observation 并切换其活动指针。
2. 每批结束或用户主动导出时，用一个一致的数据库读事务读取快照。
3. 在新的 `index/snapshots/<generation>/` 写 Parquet，压缩采用 Zstd；首版每表一个文件，避免一景一个 Parquet。
4. 核对七张表的唯一键、外键、行数、已提交路径、observation 完整性、逐计划分母及表文件哈希后写 `snapshot.json`。
5. 同文件系统内用临时文件原子替换 `index/CURRENT.json`。

读取程序先读取一次 CURRENT，再固定使用该 generation 的全部表，不能读取到一半切换版本。快照失败时保留旧 CURRENT；可以从 SQLite 重新导出。SQLite 的 read transaction 保证各表一致，但重建账本本身还依赖原始计划、manifest、commit/asset 回执，不能只凭 TIFF 文件名恢复全部意义。

快照范围明确为整个归档：`snapshot.json` 写入 `scope="archive"`、`archive_id`、所含 `plan_ids` 及各计划文件哈希。同一快照可以同时包含计划 A、B 的 memberships/windows；这些表的计划身份不能省略。其余资产、observation 和 quality 表按自身身份跨计划共享，无需为此增加一套查询表。

快照不是每资产一份。首版不自动清理快照；显式维护时必须保护正在使用、阶段报告引用及用户固定的 generation。只保留“当前＋上一代”会破坏持有旧快照的读者，不能作为无条件清理规则。规模扩大后才考虑按采集年分区 scenes/assets、按需重写受影响分区；不预先建立按地块、日期、波段的多层碎片目录。

同一输出根只有一个快照发布者；generation 使用不可复用标识，写入中目录不发布。导出持有的一致性读事务结束后再切换 CURRENT，阻止较旧提交水位覆盖较新已发布快照。旧快照只引用不可变对象，实际读取中的完整性失败仍需报告，不能因快照曾验收就忽略文件损坏。

SQLite 是单机协调机制。不要让不同主机通过普通网络共享目录同时写这套账本。

## 8. 下载、验收、恢复的具体顺序

```text
冻结地块/窗口/profile
  → 全分页 catalog，并记录零结果和产品不满足原因
  → 固定候选快照与 plan_id，按选景去重生成 expected-assets 清单
  → 只读预览订单数、预期资产和预算
  → 批量 Orders（默认 full；不做 composite）
  → 按 submission_id 保存 order_id，等待该订单实例的 manifest
  → 根据 annotations 映射每个 item/asset
  → 有界接收至 incoming/*.part
  → 校验大小、官方 digest、本地 SHA256、栅格/附件完整性
  → 写入恢复记录，逐文件同磁盘原子发布字节对象与资产回执
  → SQLite 提交资产，完整 observation 配对验收后切换组合指针
  → 发布资产/observation 的 Parquet 快照（尚无 QA 时质量表为空）
  → 地块质量统计写入 SQLite，再发布包含 QA 的新快照；按需预览
```

资产验收包括：expected-assets 对账、完整文件校验和、正确产品/波段/dtype、CRS/transform、掩膜解释、TIFF 逐块可解码。首批另验证实际研究 polygon 窗口与绘图入口。不需要为没有重编码的 TIFF 重复做 B0/JPEG 布局实验；也不能把“任意一个 TIFF 能打开”当作整单完成。

资产状态为 `pending/downloading/verified/blocked/failed`；订单另存 `provider_state` 和本地接收状态，不把 Planet 的 success 等同于本地验收完成。研究窗口的完成判据按第 6 节的 `plan_id` 限定需求。已有影像 verified 而 UDM2 缺失时，影像仍可显式读取，但默认 SR8＋UDM2 的组合及其被选中的窗口需求不能宣称完成。计划中的缺失与不可用来源保留，不通过删除记录缩小分母。

预算契约沿用现有经验：失败、中断、重试接收的字节均记入同一持久账本。Scenes 使用新的计划身份和明确预算，不挪用已结束 P5b 的余额。单资产上限和最低磁盘余量按 Scenes 规模设置，不机械继承 64 MiB 的 Quad canary 限制；同时检查下载前和流中磁盘余量。

计划固定 archive_id、plan_id、输出根、预算账本身份、总接收上限、单资产上限、并发和磁盘余量。续跑必须核对这些绑定，不能换 plan_id 或重新建账本来释放已用预算。此处接收预算计下载交付文件的响应体，包括 TIFF、UDM2、XML 和 JSON 及失败尝试；HTTP 协议开销不是该计数的组成，报告中不要把它称为网卡测得的总流量。

接收按固定块流式写盘，同时计算 SHA，不整景加载 RAM。首版采用文件级重试：失败尝试保存接收量、原因、长度和 .part 路径。重试前确认旧进程结束、目标位于本任务 incoming 内且无其他写者，再清理或截断该尝试的未发布 .part，避免每次失败留下一份大文件；预算中的历史接收量不减少。不要把“跳过已验证文件”称作 HTTP 字节级续传。Range/ETag 续传只有实现并验证后才声明支持。

资源护栏必须包住实际写入 `.part` 的 Scenes 响应体读取入口，而非只检查主影像大小或继承一个预算类。已知长度超过剩余额度时不读取正文；未知长度时每次读取上限不超过单资产与累计预算的剩余额度，并按已有持久账本协议保留失败及进程退出时的消费/预留记录。额度耗尽且不能证明正文完整时标记预算阻断，不为探测 EOF 多读一个字节，也不发布未完整文件。上述边界是受控读取入口返回的响应体字节，不声称控制操作系统、HTTP 库内部预读或网卡流量；接收适配器及测试必须使用同一计量边界。

API 的认证/权限 401/403 保存原因，不盲目重试；交付签名链接的 401/403 则允许有界地重新读取既有订单获取新链接，不能重新下单，刷新后仍失败再阻断。429 尊重 Retry-After 并有累计等待上限；临时错误做有界重试。临时签名 URL 在使用时获取，不把 token、API key 或完整敏感 URL 写入共享 Parquet、日志或仓库。

每个 request_hash 使用跨进程锁，原始请求与 `submissions/<submission_id>.json` 中的 submitting 状态先持久保存。若 POST 结果未知且缺 order_id，该提交进入待对账状态，不能再次自动 POST；对账无法唯一确认时保持阻断。恢复只继续已绑定的 submission/order；显式的新来源修订建立新的提交记录，不覆盖旧订单 manifest。部分交付保留已核验文件，并逐项标明遗漏；不通过修改分母宣布通过。

等待服务端处理达到本地时限时，保存 `order_id`、`provider_state`、最后查询时间和 `local_status=wait_deferred`，留待查询同一订单恢复；这不是文件下载失败，也不是创建新订单的理由。交付链接失效时重新查询该订单获取可用链接，超过刷新上限则阻断；服务端终态失败也保留原记录，不静默重下单。订单状态及下载链接来自 Orders 的订单查询接口。[订单查询机制](https://docs.planet.com/develop/apis/orders/mechanics/)

多个工作线程可能发布同一字节对象：使用对象锁保护“存在检查＋核验＋发布”；已有对象正确时复用，不覆盖；已有对象损坏时阻断并报告，交给明确的修复操作。不能用无条件 replace 覆盖已提交对象。

文件系统改名与 SQLite 事务不是同一个原子操作。发布前持久保存足以恢复的资产记录；分别覆盖“对象已发布但回执未发布”“回执已发布但 SQL 未提交”“SQL 已提交但索引未导出”三种崩溃位置。恢复核验后补齐剩余步骤，未提交对象不被 resolver 当成活动数据；SQL 已提交的内容可重新导出 Parquet。这个契约针对进程中断恢复，不把普通文件改名宣称为硬盘断电保护。

## 9. TIFF 查询、绘图与模型输入

建议读取接口（待实现）：

```python
resolve_scene_assets(root, plot_id, start, end, profile="sr8", *, plan_id, input_id, geometry_version, snapshot=None)
read_scene_window(root, asset_id, geometry, bands, *, geometry_crs, snapshot=None)
read_scene_timeseries(root, plot_id, start, end, bands, target_grid, profile="sr8", *, plan_id, input_id, geometry_version, snapshot=None)
```

按样地读取的 resolver 必须先固定 snapshot/generation，再在该快照内限定 `plan_id` 和该计划 `selected=true` 的关系，核对输入/profile，并固定 observation_id；同景跨窗口引用去重，不能混入另一计划的选择。返回组合中的文件路径、明确波段映射、采集 UTC 时间、质量引用和状态。按显式 `asset_id` 读取单个已验证文件同样固定快照，但不依赖计划，也不据此宣称任何计划完成。随后 `rasterio.open(path).read(indexes=..., window=...)` 只读相关窗口。非 tiled 或无 overview TIFF 的实际 I/O 可能更大，应以样本实测；Parquet 索引不会让像元文件本身变得更快。

输入版本和地块几何版本由调用者或冻结任务明确提供；同名 plot_id 有多个版本时不能任取一行。坐标转换必须知道 geometry_crs，不能假定传入几何已经在 TIFF CRS 中。profile 默认 sr8，所有 band 索引从对应 observation 的资产语义解析，不能混入同景 SR4。

- SR4 自然色为 3/2/1，SR8 为 6/4/2；SR4 的 band 4 是 NIR，不能当 Alpha。
- Visual 采用交付颜色；SR 使用明确的显示映射。渲染只输出 PNG，不修改 TIFF。跨日期对比保存一致的渲染配置。
- NDVI 等指数在读取窗口后计算，输入 mask、分母为零和缩放均明确；不默认把整景浮点指数永久保存。
- 所有来源共享相同像元格网且研究窗口可直接对齐时，按 acquired 与 observation_id 组成时序数组。
- 不同格网时，`read_scene_timeseries` 必须要求显式 `target_grid`，记录重采样；原始文件仍无损。分类掩膜用最近邻，光谱重采样策略写入模型输入 provenance。
- 同日多景单独返回，不隐式按日或月合成。需要合成时另存明确规则与逐像元/区域来源信息。

原生文件与按需模型数组可以同时满足“原始信息保留”和“方便时序分析”，无需预先为全部地块构建 Zarr 或重投影副本。

## 10. 模块与命令实现范围

尽量在现有模块边界上增加功能，不引入独立任务调度服务：

| 位置 | 改动 |
| --- | --- |
| `core.py` / `cli.py` | 产品感知 catalog；新 Scenes 请求统一默认 SR8＋UDM2；旧冻结请求按原 profile 恢复；Basemap 行为保持兼容 |
| `scene_products.py` | sr4/sr8/visual 的 bundle、asset、波段语义、必需附件 |
| `scene_archive.py` | 去重计划、批量订单、内容对象发布、observation 原子提交与恢复 |
| `scene_index.py` | 七表 Arrow schema、Parquet 快照发布与按版本查询 |
| `scene_quality.py` | 地块局部质量、缺失状态、分母和版本 |
| `resource_guard.py` | 接入 Scenes 接收路径与计划身份；保持既有预算契约 |
| `tooling/preview_zarr.py` 的相关绘图逻辑 | 抽取可共享的按波段语义渲染函数，新增 TIFF 入口；不让 SR 进入 RGBA 专用路径 |

新增可选依赖为 `scenes = [rasterio, numpy, pyarrow, shapely, pyproj, Pillow]`。普通 Parquet 用 pyarrow；本阶段未发布 GeoParquet 几何表。不要求用户为 Scenes 安装 Zarr。

已接入下列命令；除带 `--execute` 的 `scene-fetch` 外均不提交订单：

| 命令 | 输入/输出契约 |
| --- | --- |
| `scene-plan` | 候选、输入快照、profile（缺省 sr8）、full_scene、批次上限、预算 → 冻结计划；不下单 |
| `scene-fetch` | 只读取冻结计划中的 profile/产品/预算，输出根、选定批次 → 预览；显式 execute 后下单并恢复下载，不允许用 CLI 参数悄悄改产品 |
| `scene-status` | 输出根＋plan_id → 该计划预期、已验证、待处理、阻断、失败与预算；多计划总览逐计划列出，不混算完成率 |
| `scene-index` | 一致的 SQLite 状态 → 新 Parquet 快照；不访问 Planet |
| `scene-verify` | plan_id、冻结候选/需求与归档 → 本计划完整预期集合对账及资产完整性 |
| `scene-audit` | 固定地块版本、计划/快照 → 局部质量写入 SQLite，再发布含 quality.parquet 的新快照 |
| `scene-preview` | 显式 asset_id，或 plan_id＋地块/日期/profile → PNG 及渲染参数，记录所用快照和 observation |

## 11. 分阶段交付与验收

1. **产品与计划。** 默认请求生成 SR8＋UDM2，已有 SR4 冻结计划原样恢复；两地块引用同景只产生一份源资产需求；同景不同 profile 的成员关系不冲突；无 SR8 的历史窗口、未知权限与零结果均保留。增加相同输入、相同窗口和候选快照的双计划夹具：A 选择三景，B 只选其中一景；仅共享景完成时 B 完成、A 部分完成，A 的后续更新不改变 B 的选景和分母。分别检查 SQLite、同一 Parquet generation 及按计划 resolver，确认共享 TIFF 只有一份。使用官方结构的本地夹具，不提交真实订单。
2. **TIFF、订单实例与索引。** 本地模拟交付包含影像、UDM2、XML、item JSON、重复资产、缺项和损坏文件。验证原始字节不变、跨 profile 共享 UDM2、Windows 路径、文件/事务三个中断位置恢复；缺项和新旧质量混配不能发布 observation；快照失败不改变 CURRENT，固定旧快照仍可读。同一 request_hash 的两个显式提交实例分别保存订单、manifest 和 delivery_map，旧实例不被覆盖；模拟 POST 结果未知、处理等待超时及签名链接失效：未知 POST 先对账确认原提交，已有 order_id 时只查询该订单，均不能额外 POST。实际 Scenes 流式写入 `.part` 的资源验收使用下表，不以预算类单元测试替代。
3. **读取与质量。** 用已知 polygon、部分覆盖、缺 UDM2、同日多景和不同 grid 的测试验证覆盖/分类/云量的三个分母、SR8 的 RGB 6/4/2、同源复用与重采样声明。增加“TIFF 头→Parquet→重建 Affine→窗口定位”往返测试，包含非零 `b/d` 的小型合成栅格；断言六项、grid_id、角点/中心及 ROI 行列范围一致，读取像元一致。image–UDM2 配对使用同一转换规则，未知编码拒绝解析；测试不重新投影原件。
4. **真实小批次。** 前三阶段的本地验收通过后，在具体地块、窗口、输出根和预算确定的任务中，选 8–16 个具备默认 SR8＋UDM2 的唯一 Scene，不按云量排除；覆盖多地块共享来源、同日多景和实际 footprint 边缘。SR4 兼容使用本地夹具，真实下载仅在显式选定 SR4 任务时进行。完成一次真实订单→归档→索引→绘图/模型读取验收；不可用历史记录留在目录报告，不用其他景替换后声称原请求全部满足。
5. **扩大范围。** 用真实唯一资产字节、接收速率、服务端等待时间及地块可用观测数估计任务，不按地块数乘全年每日景数直接外推。

第二阶段在本地伪 HTTP 服务上使用小限额，调用待上线的同一 Scenes 接收函数与 `.part` 写盘路径，至少覆盖：

| 场景 | 必须断言的结果 |
| --- | --- |
| 已知 Content-Length，长度等于或超过余额 | 完整且恰好在限额内可验收；超过余额不读取正文并记录预算阻断；累计量不越界 |
| 未知长度，在流中耗尽单文件或累计预算 | 每次受控读取均受余额限制；停止后保留明确原因；无法证明完整的文件不发布，不超额探测 EOF |
| 下载中断后从头重试 | 失败尝试的响应体字节和重试字节都累计；清理/截断 `.part` 不减少历史消费 |
| 接收过程中退出并用新进程恢复 | 使用相同 plan/archive/预算身份；包括已接收但尚未写盘或结算的中断点；账本不归零，按原协议核对未结算预留 |
| 接收过程中磁盘余量不足 | 下一次受控读取前检查并停止，记录磁盘阻断；已发布对象和旧快照不受影响 |
| 交付链接失效，查询原订单后成功或达到刷新上限 | 始终保留原 order_id；POST 次数不增加；实际读取的错误响应体及重试正文仍累计 |
| 多类交付共同消耗小额预算 | 主 TIFF、UDM2 TIFF、XML、item JSON 及其他被读取的交付响应体均经过同一护栏；覆盖失败响应，不能仅统计主影像 |

本地回执记录有效限额、预算身份、尝试前后累计字节、未结算预留、阻断原因、订单 GET/POST 次数及对象发布结果；与伪 HTTP 的受控读取记录对账。分类统计相加必须等于同一计量边界下的总量，不能只依据最终落盘大小推断流量。这些验收全部属于既有本地模拟阶段，不新增真实 Planet 下载，也不重跑 B0 布局或性能比较。

预计持久占用为：去重 TIFF 字节＋元数据/账本＋保留的索引快照＋明确保留的派生结果。临时余量至少覆盖在途资产与计划保留余量。官方交付字节原样存盘，因此 TIFF 部分等于这些交付文件的字节和；网络流量可能因重试、额外交付件、HTTP/传输开销而更高。下载 GB 也不等于账户许可或配额消耗。

结束时按 `plan_id` 分别报告：输入与候选快照、请求窗口数、发现/符合 SR8 条件/选定的唯一 Scene 数、预期/已验证资产数、预期/已提交 observation 数；同时列出实际覆盖/质量可计算程度、复用与新增字节、接收响应体字节、文件数和耗时。归档级占用另按唯一物理对象去重汇总，不能相加各计划引用量。不能以订单返回 success 替代本地完整验收。

## 12. 本次审查结论

保留 TIFF 原件＋SQLite 运行账本＋Parquet 查询快照的总体方案，默认仍为 SR8＋UDM2。v3 的修改边界如下：

| 补齐项 | 实现前固定的约定 | 本地验收落点 |
| --- | --- | --- |
| 计划身份 | memberships/windows 含 plan_id；快照为 archive 范围，选景与统计按计划查询 | 同输入、不同选景的双计划共享资产且互不覆盖 |
| 订单身份 | request 内容、submission 动作、order 交付分开留档；超时恢复原订单 | 多订单实例共存，未知 POST/等待超时/链接刷新不重复下单 |
| transform | affine_a_b_c_d_e_f、角点/中心、格网哈希和窗口解释统一 | TIFF→Parquet→Affine→ROI 往返一致 |
| 接收护栏 | 预算和磁盘保护覆盖 Scenes 实际响应体→.part 路径及所有交付角色 | 小限额伪 HTTP、中断重跑、磁盘不足与链接刷新 |

这四项在数据库 schema 和目录实现时一起落地，不新增 Zarr、压缩格式、调度服务或独立审批平台。已经写明的 observation 原子发布、不可用历史窗口、内容寻址去重、固定 generation 和派生文件隔离继续沿用。

第 11 节前三阶段的本地回执见 `docs/evidence/scenes_local_execution_20260921.md`。8 景真实 canary 已按独立输出根和 16 GiB 预算完成，32 个资产文件复验通过，样地局部 UDM2 审计和两种预览均已生成；执行回执见 `docs/evidence/scenes_canary_execution_20260921.md`。当前结论支持 SR8＋UDM2、`full_scene` 的受控小批量使用；大规模历史下载仍需另行冻结范围和预算。
