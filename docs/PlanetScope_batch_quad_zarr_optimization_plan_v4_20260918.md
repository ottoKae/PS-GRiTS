# PS-GRiTS v4 优化计划（修订）：完整 Quad 多月批量订单与原生 Zarr

日期：2026-09-18。状态：设计稿，未部署；本轮仅撰写计划，不提交试验订单、不修改运行中的下载任务。

> 已由 [v5：完整 Quad 多月批量订单、内存输入与增量 Zarr](PlanetScope_quad_batch_memory_zarr_plan_v5_20260918.md) 替代。用户现已明确不保存本地 TIFF；下文保留源 TIFF、双份存储及相关实验安排仅为历史设计，不再执行。

## 1. 决策与范围

依据用户澄清，采用一条统一主流程：**检索完整 Quad → 按 mosaic/Quad 去重 → 多个月份的完整 Quad 合并下单 → 下载完整 TIFF 与附件 → 按原生 Quad 格网组织无损 Zarr → 按需本地提取样地和统计质量**。

“完整 Quad 复用”和“多月批量订单”同时作用于同一批数据，不是二选一。首个试点即下载多个不同月份的完整 Quad；不先实施多月云端裁剪。旧裁剪下载仅作兼容与历史证据保留，不是本次优化的开发主线。

| 层次 | 组织单位 | 职责 |
|---|---|---|
| 需求 | 样地/上下文范围＋目标月份 | 决定需要哪些 Quad，保留样地关系 |
| 去重 | series/profile＋mosaic_id＋quad_id＋revision | 多样地共享源资产，只获取一次 |
| 订单 | 多个 mosaic，每个包含所需 quad_ids | 同时合并时间和空间任务，减少订单数 |
| 归档 | Quad 原生格网＋产品类型＋年份 | 无损保存完整影像、质量层与来源信息 |
| 应用 | 样地窗口/研究 polygon | 本地读取、导出及云量统计 |

样地 AOI 只用于选块和本地提取，不作为新订单的云端 clip 几何。订单批次不决定 Zarr 的空间或时间分区；同一订单可写入多个 Quad/年度存储，一个存储也可接收不同订单的月份。

不设样地数量上限，不固定 4 km AOI，不假设每个样地只涉及一个 quad。保留用户的无云量过滤要求，质量统计在下载后执行。Scenes 继续作为事件窗口的补充；不把 Scene 原生 UTM 数据强行重采样进 Basemap quad 的事实数据层。

用户此次已明确要求设计 Zarr，因此先前“不建立 Zarr”的阶段性限制被本计划更新。现有技能仍保留旧范围描述，实施后需同步更新，但本设计不声称未实现能力已经可用。

## 2. 已核查的现状与必须修复的问题

依据：`src/psgrits/cli.py`、`src/psgrits/core.py`、`tooling/audit_monthly_quality.py`。

| 当前实现 | 影响 | v4 改动 |
|---|---|---|
| `order_request()` 每次只有一个 product | 128 个 mosaic 对应 128 个独立订单 | 引入确定性批次规划器，多产品请求与逐产品索引分离 |
| worker 包含提交、轮询、下载、校验全流程 | 本地槽位限制云端在途任务 | 分开有限的订单在途池和文件传输池，统一 API 限速 |
| `request_hash` 标识整份请求 | 改批次后 hash 变化，不能自动复用旧单月结果 | 产品级去重、订单级回执，两层身份独立 |
| `--max-orders` 先限制候选行数 | 产品数与实际订单数混淆 | 新增独立的产品/订单预算，旧参数语义兼容并提示迁移 |
| manifest 校验后任意 TIFF 存在即可 verified | 质量/来源 TIFF 可能被误当主影像；不能证明每月齐全 | 按预期 product/quad/asset 清单校验主影像和附件 |
| partial 直接整单报错 | 已成功部分不能独立完成 | 保存所有已交付完整资产，单独记录缺失产品，只补缺失项 |
| 云量仅读 `products[0]`，以 `quad_id` 配对 | 多月同 quad 会覆盖映射，产生月份错标 | 至少使用 `(mosaic_id, quad_id, asset_type, delivery_extent)` 配对 |
| 云量脚本扫描根目录所有订单且仅收一个 polygon | 多样地共享目录可能混算 | 通过显式样地—产品—资产关系计算，而非目录笛卡尔遍历 |
| catalog 对 quad 查询只留下有/无结果 | 缺少可复用 quad 清单 | 保存所有相关 quad 身份、边界、可用性和成员关系 |

已有单月数据是迁移输入，不能因请求格式变化重新购买或重下。已有裁剪 TIFF 不等价于完整 quad，不可据此将整块 quad 标为已完成。

## 3. 与 S2-GRiTS 一致及不同的设计

已阅读 `../S2-GRiTS/README.md`、`src/s2grits/zarr_writer.py`、`workflow.py` 的原生分组、缓存、提交与 canonical catalog 实现。

复用原则：原生格网作为事实层；应用阶段才投影；稳定 grid_id；缓存复用；单格网写锁；提交成功后进入 Parquet 目录；恢复状态与下游数据目录分开。

保留 Planet 特有信息：订单/request、provider manifest、月度 mosaic 周期、quad_id、UDM2 版本、像元来源与混合传感器。不能照搬 S2 的“scene 单时刻”语义，也不能删除订单凭据来迎合 S2 目录外观。

S2 当前约束 Python 3.12，PS 现有环境为另一版本；不在运行中的 PS 环境直接升级依赖。先在独立测试环境验证 `zarr/xarray/rasterio/pyarrow` 版本矩阵，形成锁定版本，再增加可选 `cube` 依赖。不复制整个 S2 工作流。

## 4. 统一身份与台账

四类键承担不同职责：

1. **logical_product_key**：series/product profile、mosaic_id、空间范围类型（clip 或 full_quad）、规范化 AOI hash 或 quad_id、处理参数。与 batch_size、worker 数、订单名称无关。
2. **asset_revision_key**：logical_product_key＋asset_type＋provider version/发布时间（若有）＋内容校验信息。上游同 ID 更新不得静默覆盖已有资产。
3. **batch_id / request_hash**：稳定排序后的待处理产品键＋实际提交 payload 的哈希；记录远端 order_id，一批对应多产品。
4. **grid_id**：网格家族/zoom、标准化 CRS、原始 affine transform、宽高及像元约定的版本化签名。quad_id 是空间标签，不单独充当跨产品全局唯一键。

首版使用一个 SQLite 操作台账（事务与唯一约束），由协调进程提交状态；原始 requests/receipts/manifest 保留。Parquet 是提交后可重建的查询目录，不承担下载过程锁与事务职能。

建议表：

| 表 | 核心字段 |
|---|---|
| `products` | product_key、series_id、mosaic_id/name、period_start/end、extent_kind、aoi_hash/quad_id、processing_signature、状态 |
| `orders` | batch_id、request_hash、order_id、provider_state、submitted/updated/finished UTC、错误类别 |
| `order_products` | batch_id、product_key、交付结果、补单原因 |
| `assets` | asset_revision_key、product_key、asset_type、quad_id、relative_path、bytes、checksum、校验来源、grid_id |
| `plot_memberships` | plot_id、research_geometry_hash、delivery_aoi_hash、product_key、quad_id、相交角色（研究边界/上下文） |
| `cube_commits` | store_id、month_slot、product_key、revision、commit_id、状态、像素校验结果 |

相同 mosaic 不同月份不会相同，不能仅用 quad_id 复用时序资产。几何规范化首版只承诺对规范坐标序列稳定，不以粗坐标舍入误合并相邻 AOI。

## 5. 统一主流程：完整 Quad 的多月批量订单

### 5.1 批次规划

先一次 catalog 冻结全部目标月份，逐 mosaic 获取与研究/上下文范围相交的完整 Quad 清单。合并全部样地需求，按完整资产身份去重，连接台账排除已 verified 和在途的完整 Quad；旧裁剪资产不能抵扣完整 Quad 需求。

按 `series + product_profile + processing_signature + delivery_settings` 建立兼容组，组内按时间、mosaic_id、quad_id 稳定排序。同一 mosaic 所需 Quad 收集为一个 `quad_ids` 列表，多个 mosaic 产品放入同一订单。空间相近样地自然共享 Quad；兼容但不相邻的 Quad 也可共单，无需生成包围所有样地的大矩形。

批大小试验为 2–3 → 6 → 12 个 monthly mosaics，首个试验即为完整 Quad。12 是待验证的候选配置，不是 Planet 上限；用户可配置。一个 Quad 的 128 个月份按每单 12 个月打包，若无其他限制则为 11 单；多 Quad 情况要同时约束每单 Quad-month 数和 bytes，不能仅按月份数估算，也不承诺 12 倍加速。

限额同时考虑 products、涉及 Quad-month/asset 数、预估 bytes、配额和当前 API/账户限制；不能用“一个 product”代表“一个 quad”。源类型不混用。每月所需 quad_ids 可以不同，禁止为方便打包补下未请求的 Quad-month 组合。

以下为拟验证 payload 形态，不是已通过该账户试验的结果：

```json
{
  "name": "psgrits-batch-<stable-id>",
  "source_type": "basemaps",
  "products": [
    {"mosaic_name": "<month-1-mosaic>", "quad_ids": ["<quad-A>", "<quad-B>"]},
    {"mosaic_name": "<month-2-mosaic>", "quad_ids": ["<quad-A>", "<quad-B>"]}
  ]
}
```

实施时用 catalog 返回的真实 mosaic_name/quad_id 替换占位符；不添加 clip、重投影或跨时间 composite/merge。该例是一单、两个月、每月两个完整 Quad，共四个 Quad-month，每个有独立资产与质量映射。具体账户的多 mosaic 交付结构仍须小批实测。若组合受限，记录原因并减小批次；仍获取完整 Quad，不自动退回云端裁剪。直取仅为后续可选传输后端。

### 5.2 调度与恢复

- 分开 `max_inflight_orders`、`download_workers`、`api_rate` 和 `batch_size`；批次试验从 1–2 个在途 batch、2–4 个传输 worker 起步，按实测调整。
- 提交、观察、传输、verify 分离；成功文件可持续下载，不要求所有批次一起结束，也不一次提交全部大档案。
- GET/下载对 429、短时网络错误、部分 5xx 做有限重试并尊重 Retry-After；POST 响应不确定时先查订单列表对账，不盲目重发。订单名字不视为远端幂等保证。
- `partial` 要区分完整已交付产品、缺资产产品和不可用产品；已完成产品保留，补单只含明确缺失项。提供 full/partial 行为配置，试验期验证后再确定默认值。
- 文件完成需校验大小/供应方摘要（有则验证），主影像可读、grid/asset 对应正确；仅存在 UDM2 TIFF 不算影像交付。
- 锁住重叠产品身份，防止多个不同 CSV 写同一产物；没有变化的完成资产优先本地验证，只有缺失/签名更新时重新请求远端。

## 6. 完整 Quad 选块、获取与复用

### 6.1 不自行画约 19.5 km 的新网格

直接使用 Planet quad 编号与其真实像素格网。4096×4096、EPSG:3857、赤道附近约 19.5 km 是当前产品规格与说明；每个资产仍读取 GeoTIFF 的 CRS、transform、尺寸、dtype，进行一致性检查。不得把四舍五入的 19.5 km 当网格步长，也不得把 Web Mercator 的米恒等于各纬度地面米。

先取得候选 quad 再做真实 polygon 相交，保存 bbox 粗筛与精确相交结果。研究边界可能跨多个 quad，下载上下文 AOI 也可能跨块；两种 membership 分别保留。不同 series/zoom/native grid 不能仅靠相同 quad_id 合并。

### 6.2 批量 Orders 为首版主后端

| 后端 | 用途 | 验证重点 |
|---|---|---|
| Orders `mosaic_name + quad_ids`（首版） | 将多个 mosaic 的完整 Quad 合并为一个订单 | 多产品支持、限制、manifest 映射和部分成功 |
| Basemaps 直接链接（可选后续） | 对同一完整 Quad 资产清单直接传输；不等同于多产品订单 | 真实格式、重定向认证、链接刷新、质量/来源附件是否齐全 |

首版先完成多月完整 Quad Orders 的交付与归档闭环，不要求同时实现直取。quad_ids 方式不加 clip。后续如评估直取，不预先假设一个 URL 包含全套 UDM2/来源文件；须验证附件完整性。认证仅发往核实的 API 主机，不把 Authorization 转发到任意重定向主机；签名 URL、API key 不进入可分享元数据。

全局去重单位是 `(series/product, mosaic_id, quad_id, asset_type, revision)`，不是 plot_id。空间邻近样地共享同一个源文件，后续局部导出不再下单。新增样地可复用已归档相应月份的覆盖 Quad；新增月份仍需获取新 mosaic 资产。

直取没有 provider checksum 时计算本地 SHA-256、校验长度和完整可读性，并标注 `checksum_origin=local`；不把本地哈希声称为已与供应方核验。首次归档仍保留原始 TIFF/附件。

## 7. Zarr 的无损定义与格网/时间组织

### 7.1 无损边界

无损是相对于已交付的 Planet 像元：保持所有原始波段、整数位深/数值、nodata、alpha/internal mask、质量字节和来源索引；不重采样、不缩放量化、不抹去云像元、不把 Visual 数值解释为地表反射率。

Zarr 不等于 TIFF 字节的可逆封装。TIFF 的原文件、metadata、provenance vector、manifest 保留为源证据。Zarr 解码后的数组必须逐块与源数组相等；文件 SHA-256 与数组校验分别记录。无损压缩不保证比已有压缩 TIFF 更小，存储预算包含 TIFF＋Zarr＋暂存峰值。

### 7.2 建议目录（实现时允许用户指定根目录）

```text
<dataset>/
  operations.sqlite
  searches/<search_id>/...
  requests/<request_hash>/request.json, receipt.json
  downloads/<order_id>/...                       # 兼容现有订单交付
  raw/<series>/<mosaic_id>/<quad_id>/<revision>/ # 直取交付；不复制旧 downloads
  cubes/<series>/<profile>/<grid_version>/<quad_id>/<year>.zarr/
  metadata/grids.parquet
  metadata/assets.parquet
  metadata/plot_memberships.parquet
  metadata/observations.parquet                  # 所有预期与实际状态
  catalog.parquet                               # 仅已提交、可读取的 cube 产品
  qa/plot_month_quality.csv
  qa/quad_month_quality.parquet
  qa/lossless_verification.parquet
  logs/<run_id>.log
```

采用 **quad × 产品 profile × 年** 分片：对用户仍是按 quad 检索的一个时间序列，由 catalog 定位年度分片。每年固定 12 个月槽位，月份未到、未发布、缺失、失败、已提交分别标识。这样并行下载乱序到达、补历史月份和恢复不需要插入移动整个十年时间轴。

同一年度分片中的一个月份只允许一个被选定的 source revision；同月多产品或修订版保留完整 observation 记录，明确 active revision，不静默覆盖。格网/profile 改变时建立独立 store 命名空间。

### 7.3 数组建议

默认数据模型与 S2 的命名变量方式一致，Rasterio 原波段与变量名映射单独保存。

| 数组/坐标 | 维度/类型 | 说明 |
|---|---|---|
| `red, green, blue, alpha` | `(time,y,x)`，源 dtype | Visual；不冒充 SR |
| SR 各波段变量 | `(time,y,x)`，源 dtype | 独立 profile，保留原波段顺序和 scale/offset，不强转 float |
| `udm2_band_1 … udm2_band_8` | `(time,y,x)`，源 dtype | 原值保存；解释依赖 UDM2 版本，不能将第 8 波段当普通互斥类别 |
| `provenance_band_*` | `(time,y,x)`，源 dtype | 按实际 raster 提供，索引在 mosaic+quad+revision 内解释 |
| `valid_data_mask`（源存在时） | `(time,y,x)` | 保留 TIFF 内部/外部 mask；不能仅由 DN=0 推断无效 |
| `time, x, y` | 月份坐标与原生像元中心 | `x/y` 从 transform 推导，保留 y 方向；非标准旋转网格拒绝强塞一维坐标 |
| `time_bounds` | `(time,2)` | 月度标称区间，实际 provider 周期另存 |
| `image_present, udm2_present, provenance_present` | `(time,)` | 缺质量层不等于缺影像 |
| `slot_status/commit_id` | `(time,)`＋提交记录 | 未提交月份不可视为可读观测 |

数组填充值只用于物理空槽，不代表观测。读取接口必须以 committed/image_present 和像元 mask 联合判定；避免 xarray 自动把合法的 0 DN 当成缺测或强转 float。测试原始解码和分析读取两种行为。

月度 `time` 标识该月，不声称是全块统一拍摄时间。元数据保存 provider 的 first/last_acquired 原值及端点语义、发布时间、mosaic_id 和 source scene/acquired 映射。用于采伐日期验证时仍查询 provenance。

### 7.4 分块和压缩候选

采用 Zarr format 3 作为首选，与 S2 当前 create_array/dimension_names 方式对齐，但显式固定格式和 codec。试验 `Blosc + Zstd(level=3) + bitshuffle`，无 lossy codec；按 dtype 测试是否需要普通 shuffle。

初始候选：每变量 chunks=`(1,512,512)`，shards=`(1,2048,2048)`。空间块适配小样地读取，时间块为 1 便于月度写入与恢复；shard 控制大量小文件。对照 `(1,1024,1024)` 非 sharded 配置，比较 RGB 显示、样地全时段读取、写速、磁盘大小和文件数。Zarr 3 sharding/xarray 在选定环境通过后才启用，不在文档中预先承诺压缩比。

### 7.5 提交与版本安全

一个 store 同时只有一个 writer；网络并行不等于允许并行修改同一 Zarr。写单月槽位时先记录 pending，按窗口写全部可用资产，回读逐块校验，再原子提交该月记录，最后发布 catalog。缺失 UDM2 允许影像月份提交，但必须 `udm2_present=false`。

reader 只读取提交索引可见的槽位；不能将一次裸 `open_zarr` 当完整性验证。崩溃留下的未提交槽位重写，不把部分 chunks 加入 catalog。季度/年度 metadata consolidation 与读锁/写锁协调，不让读者拿到旧的已发布状态。已提交修订的替换采用新 store generation 和 catalog 原子切换，保留旧版本直到明确的保留策略执行。

## 8. 元数据及质量报表

格网层：quad_id、grid_id/version、zoom、CRS WKT/EPSG、原 affine、width/height、中心坐标规则、projected bbox、WGS84 footprint、dtype/band profile。

观测层：series、mosaic_id/name、标称 month、provider 时间范围、发布时间、revision、传感器集合/未知、asset provenance、UDM2 version/未知、处理工具、clip/full_quad、订单/直取来源、原文件哈希、Zarr path/group/time index、commit_id、软件环境版本。

长期 catalog 字段向 S2 canonical schema v7 的 grid、time、bands、relative paths、processing_signature 和 complete 状态对齐；另保留 Planet 扩展字段。兼容 GRiTS-Resolver 要做实际 schema/读取验收，不能只因字段同名就宣称兼容。跨传感器投影属于 resolver 的派生读取，不改原始 quad 像素。

质量分两层：

- `quad_month_quality`：整块的覆盖及质量分类分布，供运行审计。
- `plot_month_quality`：按研究 polygon 联合覆盖的 quad 窗口计算，不使用整块云量替代样地云量，也不重复计入相邻像元。

后者至少包括 `plot_id, month, mosaic_id, source_revision, expected_area, valid_area, coverage_fraction, quality_known_fraction, clear_fraction, cloud_fraction, shadow_fraction, haze_fraction, snow_fraction, unusable_fraction, status, source_asset_keys`。类比例的分母明确标注为“研究范围内有影像且质量已知的像元/面积”；无质量覆盖时比例为 NA。同时报告质量未知比例，不能因缺失像元被排除而把结果称为全样地无云。

跨 quad 若格网一致，可按唯一 native pixel 计数；精确面积比使用有记录的相交面积权重，不用 EPSG:3857 平面面积冒充真实地面面积。保留当前像元中心口径作为 legacy_method，用新 method_version 区分，避免悄悄改变论文统计。

状态保留 `missing_image_or_udm2`，并增加明确的 asset 缺失字段，区分未发布、无覆盖、无权限、下载失败、质量层历史缺失与未完成。完整报表从目标 plot-month 清单 left join，不能只输出成功月。来源混合含 RapidEye 的历史月保留事实，不推断缺质量=0%云。

W16 已有目标报告继续为 `D:/PlanetScope_plot_validation/W16_007360/qa/monthly_quality_2016_2026.csv`。它只在全批次状态核对后作为完整报告发布；期间快照注明时间与缺项。

## 9. 代码实施顺序

| 阶段 | 代码位置（新增为拟定） | 产物与验收 |
|---|---|---|
| P0：身份与旧数据迁移 | 新 `inventory.py`；沿用 core 哈希和文件校验 | 从旧 requests/downloads 导入产品/资产关系，重复运行零新增订单；裁剪不误当完整 quad |
| P1：Quad 检索和需求去重 | 新 `quads.py`；扩展 catalog | 全时段 Quad 清单、精确相交、样地关系、缺月状态；仅检索不下单 |
| P2：完整 Quad 多月订单 | 新 `planning.py`；调整 cli/core | mosaic→quad_ids 聚合、稳定批次、逐资产校验、partial 恢复；首试 2–3 月完整 Quad |
| P3：质量映射和本地提取 | 新 `quality.py`；现有 tooling 变兼容入口 | 多月同 Quad 不覆盖、多样地归属正确、跨块覆盖与完整缺测月表 |
| P4：quad Zarr | 新 `cube.py`、`metadata.py`；新增可选依赖 | 年分片、原生网格、codec 基准、无损逐块验证、写锁与恢复 |
| P5：试点扩展与文档 | 参数化运行配置、README、技能 | 用真实试验选择完整 Quad 批大小；更新旧技能主流程、Zarr 范围与新用法 |

P2 在公开使用前必须合并 P3 的质量映射修复，不能先批量交付再用旧 quality 脚本误算。P1→P2→P3→P4 构成同一完整 Quad 主流程；首个端到端试点即验证“多月完整 Quad 共单→Zarr→样地质量表”。先保持 PSScene 单景路径稳定，后续复用 product-ledger 扩展 Scene 批次。

拟新增命令（尚未实现）：`psgrits plan`、`psgrits execute --plan ...`、`psgrits status`、`psgrits quads catalog`、`psgrits cube build/verify`、`psgrits quality`。旧 `catalog/download` 保留兼容入口；新计划显式列出产品数、订单数、预计 quads/bytes、复用项和未知成本，不把“预览”变成下单。

## 10. 试验与验收

### 10.1 真实试验矩阵

1. **完整 Quad 订单粒度**：相同 Quad-month 需求与附件，测试 2–3 月、6 月、12 月组合；同一账户/相近时间条件记录缓存与先后顺序影响。有可比的完整 Quad 单月证据时作为基线，旧裁剪订单速度不作等量基线。已完成资产优先离线回放；重复远端订单仅作为明确列入试验预算的对照，生产规划不重订。
2. **空间复用**：先选覆盖 W16 研究/上下文范围的实际 Quad 集合，在一单内获取 2–3 个月；扩展到两个共享 Quad 的样地和一个跨边界样地。验证重复需求只下载一次、本地提取全覆盖、像元/掩膜与源 TIFF 一致；已有裁剪 TIFF 只作适用范围内的历史对照，不为本计划新建云端裁剪订单。
3. **历史差异**：有 UDM2、缺 UDM2、混合来源和新版 UDM 的月份；不能只挑近期晴空月。
4. **存储基准**：真实原始 TIFF 上测试 chunk/codec/shard，统计压缩后大小、原始未压缩数组大小、相对 TIFF 大小、文件数、写入时间和样地时间序列读取延迟。

所有下载效率统一以“开始提交至全部预期完整 Quad 资产校验完毕”为端到端指标；云端排队、处理、网络、校验、Zarr 编码和 QA 分阶段计时。按实测调整批大小和传输并发，不预设 batch 或 Zarr 必然更快。

### 10.2 必须通过的行为测试

- 同一批次改变排序/重跑不重复订单；跨旧单月与新批次仍能识别已完成和在途产品。
- 同一个 quad_id 连续两月、不同 series 和不同 revision 不串月/覆盖。
- 主影像缺失但质量 TIFF 存在仍判交付不完整；早期 UDM2 缺失是质量状态，不丢有效影像。
- partial、超时、短暂断网、响应不确定、签名过期、进程中断均保留已完成资产；不盲重 POST。
- 同一 quad 服务多个样地只下载一次，跨块样地覆盖完整，不双重统计。
- TIFF→Zarr 对所有源波段及 mask 逐块相等，CRS/transform/dtype 相符；0 DN 保留；未提交槽位不能读作观测。
- 同一 store 多 writer 被正确排斥；崩溃后恢复不发布半月数据，历史补月不扰动已提交月。
- 质量表有所有目标月；所有未知质量保留 NA，完整样地云量不能从局部质量推断。

测试代码放项目 `tests/`；临时数据位于工作区 `.tmp/tests/psgrits/<run-id>/`。真实试点回执与性能证据放正式 run/qa 目录。版本更新不自动停止旧任务或删除源数据。

## 11. 完整 Quad 批量方案的规模预算

分别计算而不混淆：

```text
requested_plot_months = 所有样地的目标月份数之和（不是订单数）
unique_quad_months = 去重后的 (series, mosaic_id, quad_id, revision) 数
api_products = 各批次中 mosaic + 所需 quad_ids 列表的数量之和
batch_orders = 满足月数、Quad-month/asset 数及 bytes 等限制的批次规划输出数
quad_reuse = 样地-quad-month membership 数 / unique_quad_months
total_disk = 原始交付 + Zarr实测字节 + 元数据 + 暂存峰值 + 备份预算
```

只用本样地裁剪的约 2–3 MB/月不能估算原始 Quad；未压缩 RGBA 大小也不能当实际网络传输量。使用完整 Quad 试点给出 bytes/Quad-month、秒/Quad-month、总 wall time、配额核查结果；同时报告共享样地数量和复用率。样地分散时复用率较低，应如实增加预算，不自动改变用户选定的完整 Quad 策略。无云量过滤的采集要求保持不变。

## 12. 文档证据与待验证点

核查日期：2026-09-18。官方能力与此处的工程选型分开：

- [Orders reference](https://docs.planet.com/develop/apis/orders/reference/)：products 数组和订单状态；具体账户多 mosaic＋quad_ids 组合及交付结构仍做真实试验。
- [Orders overview](https://docs.planet.com/develop/apis/orders/)：批量订单建议、速率和 concurrent weight，不能从本地线程数推导加速比。
- [Sources](https://docs.planet.com/develop/apis/orders/sources/) / [Tools](https://docs.planet.com/develop/apis/orders/tools/)：Basemap geometry 与 quad_ids 区别；quad_ids 不配 clip；月度产品保持独立。
- [Basemaps reference](https://docs.planet.com/develop/apis/basemaps/reference/)：quad 查询、下载链接和来源 items；身份字段取自返回数据。
- [Mosaics specs](https://docs.planet.com/data/imagery/basemaps/) / [UDM](https://docs.planet.com/data/imagery/udm/)：原始网格、产品类型、传感器与质量版本。
- [Zarr arrays](https://zarr.readthedocs.io/en/stable/user-guide/arrays/)：分块、codec 和 sharding；所选版本的互操作性由本地试验确定。

本轮交付是修订后的优化计划。实施主线统一为：完整 Quad 检索去重→跨月份合并 Orders→完整资产校验→原生 Quad Zarr→本地样地读取与质量表。完整 Quad 复用从第一批订单开始，不作为多月裁剪之后的另一路线。当前尚未修改下载代码或提交试验订单。
