# PS-GRiTS v5：完整 Quad 多月批量订单、内存输入与增量 Zarr

> **历史方案，已由 [v6：完整 Quad 直取、跨月并发、增量 Zarr](PlanetScope_quad_direct_zarr_plan_v6_20260918.md) 替代。** W16 账户实测的 Planet HTTP 400 明确指出每个 Basemap Orders 请求只接受一个 Basemap 产品；本文关于多月共单的设计不再执行。

日期：2026-09-18。状态：实验与实施设计，尚未实现、尚未提交新订单。本计划替代 v4 的存储、恢复及试验安排。实际参考项目位于 `D:/Project/claude-demo/data_pipeline/S2-GRiTS`。

## 1. 最终目标与明确约束

统一主流程：

```text
样地/上下文范围与日期
  → 查询各月 mosaic 与完整 Quad
  → 跨样地去重 Quad-month 需求
  → 将多个月份的 quad_ids 合并下单
  → 等待订单 manifest、解析逐资产交付关系
  → 单个源资产接收到受限内存
  → 按窗口解码、无损压缩写 Zarr、读回校验
  → 提交资产/月状态并释放内存
  → 从 Zarr 增量读取时间序列、统计样地质量
```

1. **完整 Quad 与多月批量同时执行**。首个试点就是多个 mosaic 的完整 Quad 共单；样地 AOI 仅用于选块和本地读取，不作为云端 clip 几何。
2. **新增生产流程不把 TIFF 写到本地文件系统**，包括主影像、UDM、sourcetrace 栅格、`.tif.part`、临时栅格、磁盘缓存或改扩展名保存的原始栅格。TIFF 是远端交付格式和短暂内存输入；Zarr 是唯一持久栅格格式。
3. 保存必要的非栅格证据：配置与几何、检索快照、订单请求/回执、manifest、原生栅格头与标签、来源映射、校验摘要、提交日志、质量表。签名下载链接和密钥不作为长期元数据保存。
4. 支持新月份追加、历史缺月补齐、更早/更晚年份扩展、乱序到达和重复运行去重。新月份不重写已有月份像元。
5. 保持无云量过滤；质量在归档后统计。缺失 UDM 不等于无云，Visual 不等于地表反射率，月度标称日期不等于每个像元的真实拍摄日。
6. 此要求适用于新架构。已有 TIFF 仅登记现状，不自动删除、迁移或中断正在运行的旧任务。旧裁剪数据不能被当作完整 Quad 已归档。

技能中先前默认保留原始 TIFF 的做法由用户本次要求更新；借鉴其可追溯性要求，改为保留上述元数据与 Zarr 校验证据。当前轮次只更新计划。

## 2. 对现有计划与代码的审查结论

| 问题 | 证据/影响 | v5 修正 |
|---|---|---|
| v4 仍保存 TIFF＋Zarr | §6.2、§7.1、raw/downloads 目录和空间预算均保留源栅格 | 新流程只存 Zarr 和必要元数据；内存输入无磁盘回退 |
| 单月裁剪请求仍是当前实现 | `src/psgrits/core.py:276` 的 order_request 使用 geometry＋clip、单个 product | 基于完整 Quad 清单构建多 mosaic 的 quad_ids 请求 |
| 下载与校验依赖本地 TIFF | `core.py:305` 写 `.part`；`:319` 检查本地文件；fulfill 的交付循环依赖路径 | 分离传输、资产解码、Zarr 校验和提交，不以 TIFF 路径作为完成证据 |
| 批次哈希被当作唯一完成标识 | 改 batch_size 或换候选 CSV 后不能独立复用产品 | 产品/资产身份独立于订单；Zarr commit 才是本地完成依据 |
| 多月质量映射会错配 | `tooling/audit_monthly_quality.py` 读取 products[0]、按 quad_id 配对并读取 TIFF | 根据完整资产键连接，改从已提交 Zarr 与来源索引读取 |
| 缺少 RAM 调度约束 | 批次与 worker 增大可能同时加载全部影像/附件 | 订单并发与资产内存并发分开；按字节预约和背压 |
| v4 对 sharding 写入粒度不明确 | 小窗口反复修改同一 shard 可引起重复压缩与读改写 | 写入窗口对齐完整 shard；读取可使用较小 chunk |
| v4 修订版可能复制整年 store | 违背此次节省存储的目标 | 修订只新建受影响月份/组件的 revision，目录原子切换 |
| 无 TIFF 后仅有文件摘要不足以复验像元 | 源文件不再可从磁盘回读 | 源字节校验＋像元逐块对照＋持久块摘要，三类证据分别记录 |

代码行号是本次审查快照，实施时按函数核对。当前功能不能通过改一个配置立即切换到此流程。

## 3. 从 S2-GRiTS 学习什么，哪些不能直接照搬

| S2 设计/事实 | 本地证据 | PS 的采用方式 |
|---|---|---|
| writer 可以直接使用远端 URL | `src/s2grits/zarr_writer.py:346–355` 的 remote_stream_first | 参考输入抽象；首版默认选可验证整文件摘要的 MemoryFile 输入 |
| 分窗口读取并写入原生数组 | `zarr_writer.py:535–566` | 按原生窗口处理 Planet 多波段数据，保留 dtype、mask 和格网 |
| grid_id 与 grid_signature 校验 | `zarr_writer.py:366–440` | 用实际 CRS/affine/尺寸检查，不以约 19.5 km 重新划网格 |
| 每个变量保存原生类型 | `zarr_writer.py:488–506` | 图像、质量、来源分别建变量或原生格网组 |
| 操作系统锁、写完再记录提交 | `locking.py:8–50`；`zarr_writer.py:73–77, 708–719, 742–743` | 每 store 单写者；提交记录与下游目录分层 |
| 相对路径、Parquet 重建/替换 | `catalog.py:48–60, 110–150`；`workflow.py:412–424` | 可搬迁资产定位；目录可从持久提交记录重建 |
| 主流程仍会缓存 TIFF | `workflow.py:477–485`→`asset_cache.py:87`→`zarr_writer.py:249–265` | **不复制缓存预取链路**；remote_stream_first 不代表整个 S2 工作流无 TIFF |
| 可另行导出 raw_assets | `workflow.py:394–410` | PS 新入口禁用原始栅格导出和隐式临时缓存 |
| 时间写入为尾追加 | `zarr_writer.py:606–609, 656–658` 以 item_id 去重、committed_count 为新位置 | PS 使用稳定月份槽位；补旧月不会追加到时间轴末尾 |
| 写入与目录不是跨组件事务 | writer 提交后 workflow 才更新 Parquet | 明确崩溃重建协议，不把一次 resize 当成月份完成 |

S2 当前测试的 remote 输入仍有本地 TIFF 路径，连续追加测试不证明 signed URL、内存上限或历史补月已通过；PS 必须独立验证。S2 的 10/20/60 m 分组和默认 uint16 不直接适用 Planet。

## 4. 全时段检索、去重与多月完整 Quad 订单

### 4.1 三张清单

- `requested_plot_months`：样地、研究边界、上下文范围、目标日期和选择理由。
- `required_quad_months`：series/profile、mosaic_id/name、period、quad_id、覆盖与权限状态；合并所有样地需求后去重。
- `plot_quad_memberships`：一对多/多对多对应关系，标明研究边界与上下文角色。

查询分页必须完整。bbox 仅粗筛，以实际 Quad footprint 与目标几何相交确认。不同月份可用 Quad 不同，缺月、无覆盖和无权限单独记账。已有同 Quad 的不同月不能抵扣新月份需求；已有裁剪 TIFF 也不能抵扣完整 Quad。

### 4.2 批次形成

先剔除已提交、在途资产，再按 `series + profile + processing_signature + delivery_settings` 分组。组内稳定排序；每个 mosaic 汇总需要的 quad_ids，再将多个 mosaic 放入同一订单。兼容的不同 Quad 可以共单，多个样地共享同 Quad 只产生一份需求。

```json
{
  "name": "psgrits-<stable-batch-id>",
  "source_type": "basemaps",
  "products": [
    {"mosaic_name": "<month-1>", "quad_ids": ["<quad-A>", "<quad-B>"]},
    {"mosaic_name": "<month-2>", "quad_ids": ["<quad-A>"]}
  ]
}
```

这是一单三个 Quad-month；不为了凑批次增加 month-2 的 Quad-B。不加 clip、merge 或 reproject。以上为待账户实测的请求形态，不代表本地 builder 已支持。[Planet Orders Sources](https://docs.planet.com/develop/apis/orders/sources/)

试点从 2–3 个 mosaic 开始，后续比较 6、12 月。批大小同时受 Quad-month 数、资产数、预计传输量、处理配额和可消费速度约束；不只按月份数限额。无论订单包含多少个月，本地同时在内存中的资产数单独受限。

首版只实现批量 Orders 后端；Basemaps 直接下载可后续复用同一资产入口，不作为本轮前置要求。订单 success/partial 与本地归档状态分离。等待 manifest 就绪后解析可用交付，不猜测文件名或提前读取尚未完成的文件。[Planet Delivery](https://docs.planet.com/develop/apis/orders/delivery/)

若无法唯一确认资产的 `(mosaic_id, quad_id, asset_type, revision)`，标记 `ambiguous_asset_mapping` 并停止该资产摄取；不能凭 products 顺序、文件返回顺序或仅 quad_id 猜测月份。

## 5. 无本地 TIFF 的内存输入

### 5.1 默认：单资产内存接收，分窗口解码

选择 `streamed HTTP → empty rasterio.MemoryFile → window reads → Zarr` 作为首版基线。MemoryFile 支持分段写入后再打开；**它仍需在 RAM 容纳一个源文件的压缩字节，不是接收几个字节就能解码任意 TIFF 窗口**。[Rasterio MemoryFile](https://rasterio.readthedocs.io/en/stable/topics/memory-files.html)

执行顺序：

1. 解析 manifest、逐文件 metadata 和来源映射，确定资产归属、大小与摘要。为源文件、内存分配开销、解码窗口、编码/读回缓冲预约 RAM；预约不到则等待。
2. 从现有订单取得当前有效的交付 URL，分段写入空 MemoryFile，同时累计字节数、SHA-256 及 manifest 给出的摘要算法。禁止 `response.content → BytesIO → MemoryFile` 的多份全文件复制。
3. 完整接收后核对长度和供应方摘要；校验失败则丢弃内存输入、记录失败并有限重试，不发布像元。
4. 打开内存数据集，提取全部科学解释所需头信息、各 metadata namespace/波段标签、nodata、scale/offset、color interpretation、mask flags、CRS 和 transform。按原生窗口读取，逐窗口写入无损 Zarr。
5. 在源窗口仍可用时读回 Zarr，逐波段/掩膜验证一致并记录块摘要。资产所有预期窗口和元数据验证完成后提交该组件。
6. 关闭数据集与 MemoryFile，释放 RAM，再处理下一资产。主影像、UDM、来源栅格逐个处理，不同时保留一个订单的所有源文件。

Pixel-interleaved 多波段 TIFF 优先在同一窗口读取所需波段，减少重复解码；内存预算不允许时减小窗口，不调用无窗口的全图 `read()`。写入分块与读取分块在试验中联合评估。

首批核实资产是否自包含。若 manifest/metadata 指明依赖外部 `.msk`、`.aux.xml` 等侧车文件，必须把依赖作为同一摄取单元放入关联的 `/vsimem/` 路径，或显式解析并保留；它们的大小也计入 RAM 预算。首版无法识别该依赖时拒绝提交组件，不能因 MemoryFile 没找到侧车而把默认 all-valid 掩膜视为源事实。

### 5.2 可选优化：显式远程 Range 窗口读取

后续可测试 `/vsicurl/` 对 COG 的随机读取，不作为首版必须实现的第二条流程。必须确认实际 Range 响应/Content-Range、稳定对象身份、附件可访问性、签名刷新、GDAL 内存缓存限制和端到端性能。只看到 Accept-Ranges 不能证明行为正确。[GDAL Virtual File Systems](https://gdal.org/en/stable/user/virtual_file_systems.html)

Range 读取全部 Quad 的像元不一定减少网络量；可能增加请求与重复块读取。它也不能自然给出整个原始 TIFF 的文件摘要。若启用，记录 `source_file_checksum_verified=false` 及明确的像元校验范围，不冒充完整源字节校验。需要完整文件验证时，选择默认 MemoryFile 模式。

不能使用会自动下载到临时磁盘的通用 URL/filecache/simplecache/spooled 回退。内存不足、端点不支持目标读取方式时，等待、降低并发或报告 `memory_budget_exceeded/unsupported_transport`，不偷偷落 TIFF。

### 5.3 RAM 预算与背压

```text
reserved_RAM = Σ(单个在途资产压缩字节预算 × 分配开销系数
                 + 解码窗口 + 编码窗口 + 读回窗口 + 附件掩膜)
               + GDAL缓存 + Zarr/codec并发缓冲 + 调度/元数据开销
```

初始只允许 1 个完整资产输入在途，实测后增至 2；不是按订单数分配 RAM。MemoryFile 容量增长可能暂时复制缓冲，预算应保守并监测进程 RSS/峰值。未知长度先使用 manifest 大小，仍未知则设置硬接收上限并在超过时终止；声明长度不可信时按实际累计字节再检查。

预取队列只放资产描述/短暂 URL，不放无上限 bytes 或 ndarray。写入慢于接收时暂停接收新资产；限制 GDAL、codec 和 Zarr 各自的内部并发，避免外层 2 个 worker 内部展开几十个缓冲。批量订单减少控制开销，不能据此无限提高本地内存并发。

一块 4096² RGBA uint8 解码数组约 64 MiB；8 波段 uint8 质量层约 128 MiB。这些只是整数组量级，不是压缩下载量或所需峰值。默认只解码空间窗口，并把真实 TIFF 字节数与进程峰值纳入试点报告。

## 6. 无损的范围与长期可追溯性

无损相对于 Planet 实际交付栅格的**全部基础分辨率像元与科学解释所需信息**：原始波段顺序、dtype/位深/值、nodata、alpha、逐波段/共享 mask、质量层、来源索引、CRS/affine/尺寸、scale/offset 和分类/颜色表。保持云像元，不进行重投影、插值、归一化或浮点转换。

源 TIFF 自身若已采用有损编码，本流程只能保持其解码值，不能恢复上游信息。Zarr 不是 TIFF 字节封装，不承诺恢复相同 TIFF 压缩布局、原始文件字节或预览金字塔；科学数据解释相关标签必须保留。

三类验证分开：

| 证据 | 验证内容 | 长期记录 |
|---|---|---|
| 源字节校验 | 完整 RAM 输入与 manifest 摘要/大小一致 | 供应方摘要、计算摘要、算法、字节数、验证状态 |
| 转换时像元验证 | 源窗口与 Zarr 解码窗口一致 | 变量、窗口、dtype/shape、规范化字节序规则、块摘要、格网签名、校验版本 |
| 后续 Zarr 审计 | 当前 Zarr 解码与已提交块摘要一致 | 全量/抽样范围、结果、审计时间 |

摘要编码明确固定变量顺序、窗口位置、字节序和 dtype；浮点来源若出现，定义 NaN 位模式与有符号零的验证规则，不能用近似相等替代无损。图像所有波段和源 mask 都要覆盖，不能只比 RGB 缩略图。

关闭 MemoryFile 后，长期可证明 Zarr 与当时已验证数据一致；若以后要重新独立对照 Planet 源文件，需要重新获取上游数据。只保存 SHA-256 不能恢复源 TIFF。计划据此强化写入时验证和 Zarr 定期完整性审计，不保留第二份栅格副本。

非栅格 source metadata、sourcetrace 矢量及其编码/CRS保留在 provenance 目录，来源查找表可存 Parquet。避免为每个样地重复保存同一份元数据。主影像、UDM、来源栅格若格网不同，分别保存其原生组和变换关系；无法解释时停止该组件，不重采样后声称原生无损。

## 7. 原生 Quad 格网与 Zarr 结构

Quad 是空间索引，实际 TIFF 的 CRS/transform/width/height 是格网依据。不按近似 19.5 km 画新网格。grid_id 由标准化 CRS、精确 affine、尺寸、像元约定和 schema version 构造，保存 quad_id、series/profile 和原始字段。不同产品或不同格网版本不因 quad_id 相同而混合。

```text
<dataset>/
  operations.sqlite
  searches/<search_id>/...                         # 不含密钥/有效签名URL
  orders/<order_id>/request.json, receipt.json, manifest.json
  provenance/<asset_revision_key>/metadata.json, raster_header.json, ...
  cubes/<series>/<profile>/<grid_id>/<quad_id>/<year>.zarr/
  revisions/<series>/<profile>/<grid_id>/<quad_id>/<month>/<revision>.zarr/
  commits/<commit_id>.json                         # 不可变、可重建目录
  catalog/snapshots/<snapshot_id>/...parquet
  catalog/current.json                            # 原子发布指针
  qa/plot_month_quality.csv
  qa/quad_month_quality.parquet
  qa/lossless_checks.parquet
  locks/
  logs/
```

新目录不创建 raw、下载 TIFF 或栅格临时缓存。必要的 Zarr chunk/shard 原子写临时文件属于最终存储写入过程，必须有界；它们不是 TIFF 缓存。已有下载目录保持原状，由迁移索引标记 legacy 来源。

数据变量按实际 profile 建立，不能先假定所有月份都有相同四波段：

- Visual 的实际图像波段与 alpha；SR 各波段在独立 profile 保存原生值与 scale/offset。
- `udm2_band_*` 原始值和版本；无 UDM2 时有明确缺失状态。旧 UDM 或未知类型单独解释，不能套用新版本。
- `sourcetrace_band_*` 原始索引，关联该 mosaic/quad/revision 的来源表。
- 源 mask：共享或逐波段保存，含来源/语义；不以 DN=0 替代源 mask，不把缺测类直接改写到源像元。
- `time, time_bounds, x, y`、提交索引及组件状态。坐标从原生 transform 推导；旋转格网不硬塞一维 x/y 模型。

图像和其相同格网附件可共组；不同原生格网组件使用独立组。填充值用于空槽，读取必须结合提交/可用性状态；不让 xarray 默认解码把合法零值丢失或改变类型。

## 8. 增量时间轴：新月、历史补月与修订

### 8.1 默认物理布局与逻辑时间轴

采用 **Quad × profile/grid × 年** 的 Zarr 分片，每年预定义 12 个月份槽位，`slot = month - 1`。创建数组形状不会写出每个空月的整幅像元；禁止显式填满空槽。跨年由 catalog 和 `open_quad_timeseries(...)` 读取层按年月组织为连续逻辑时间轴。

这是“可持续增量的时间序列”，不是一个不断 resize 的单一物理 Zarr 文件。选择年分片是为了稳定定位历史月份、避免插入重排和十年 store 元数据变更；首版只实现这一种写入布局。用户请求范围、已发布范围和已提交月份由索引表达，不能因 store 有 12 个坐标就称未来月份有观测。

| 情景 | 写入动作 | 已有像元是否重写 |
|---|---|---|
| 当前已归档至 2026-08，新增 2026-09 | 写 2026 年 slot=8，更新提交与目录 | 否 |
| 已有 2026-01、03，补 02 | 写 slot=1；读取仍按 01、02、03 排序 | 否 |
| 新增 2027-01 | 创建 2027 年分片，写 slot=0，目录扩展 | 否 |
| 后来追加更早的 2015 年 | 新建对应年度分片并加入目录 | 否 |
| 同一源 revision 重跑 | 核对提交身份与必要完整性，跳过 | 否 |
| 原本缺 UDM，后来可获取同源 UDM | 写缺失组件，产生新 observation snapshot | 图像不重写 |
| 已有月份源内容被供应方修订 | 为受影响组件/月建立 revision store，校验后切换 active 映射 | 原版不原地覆盖 |

修订目录只保存变更的月份/组件；不为单月修订复制整年/十年立方体。新快照记录兼容组件的完整映射；不同 mosaic/revision 的 UDM 或来源信息未经关联验证不能搭配旧图像。长期保留多少历史修订是独立数据政策，当前不自动删除旧版。

### 8.2 实际增量运行逻辑

每次运行重用原配置或显式扩展日期，查询目标范围及尚未解决的缺月，生成 `missing_quad_months / missing_components`。`max(committed month)` 不是唯一水位线，因为历史月份可能晚发布或曾失败。仅对缺项计划获取；已提交同 revision 不再次下单。

未知 provider revision 在检索阶段保存 provider 时间戳/etag（若有）作为提示，不把 etag 一概当 MD5。最终 revision 结合 manifest/接收摘要确认。供应方无稳定版本提示时，“只补缺”不能保证发现所有上游改版，应把可选 refresh/revision audit 与常规增量区分并记录范围。

逻辑读取层以已提交 catalog 快照为依据：按月选择 active revision，缺影像留缺测状态，缺质量留 NA；按研究 polygon 精确读取相交窗口，跨 Quad 去重。只有满足同格网/同 profile 的时间片可以拼为同一个数据立方体。

## 9. 分块、压缩与提交恢复

### 9.1 首版压缩候选

验证并锁定兼容的 Python/rasterio/GDAL/zarr/xarray/pyarrow 版本；不直接升级运行中的旧环境。采用稳定的 Zarr v3 常规 chunk 模型，不依赖实验性不规则块。

比较两种无损配置，测试后选一个默认：

- 基线：`chunks=(1,1024,1024)`，无 sharding。
- 候选：`chunks=(1,512,512)`、`shards=(1,2048,2048)`，写入以完整空间 shard 为单位，内部读取可较小。

时间 chunk/shard 均为 1，保证不同月不共用同一像元 shard。候选 codec 为 Blosc/Zstd level 3，shuffle/bitshuffle 按 dtype 实测选择。Zarr 官方指出 sharding 写入应以整 shard 为单位；不能在宣称节省内存的同时忽略 shard 编码缓冲。[Zarr arrays](https://zarr.readthedocs.io/en/stable/user-guide/arrays/)

单波段 2048² uint16 窗口约 8 MiB，多波段同时解码、写入及校验还需额外缓冲，均纳入 RAM 预约。比较 CPU 时间、进程峰值、存储字节、文件数、样地多月读取耗时；不预设 Zarr 比源压缩 TIFF 更小。消除的是同时持久保存 TIFF 与 Zarr 的重复。

### 9.2 单写者与组件提交

锁粒度为完整 store identity，同一 store 同时只有一个 writer。操作台账由协调器事务更新；避免多个不同订单或进程争写同一 Quad-month。reader 只按提交快照读取，不把一次裸 open_zarr 作为完整性证明。

```text
planned → ordered → remotely_ready
                    → receiving_in_ram → writing_uncommitted
                    → byte_and_pixel_verified → component_committed
                    → observation/catalog snapshot published
```

主影像、UDM、来源栅格各有状态。主影像已提交但 UDM 传输失败时保留图像，标记 `quality_pending`，重试只取缺失组件；不能立即把暂时失败归为历史缺失。经 catalog/manifest 与产品规则确认不存在的附件标为 `unavailable`，允许图像观测公开但质量未知。存在未消费 manifest 资产的批次不报“全部归档完成”。

提交步骤：写前登记事务与目标槽位→写完所有预期窗口→完成源字节及像元校验→关闭/flush 存储→持久化不可变 commit record→更新台账→生成 catalog 快照并原子切换 current 指针。commit 是恢复证据，SQLite 和 Parquet 可以重建；其间不是一个天然跨文件事务。

为已提交月份的像元不再原地写入；月份状态/time 辅助数组不是唯一权威，避免共享小数组更新影响旧读者。修改结构性元数据需锁与读写协调，首版不使用可能过期的 consolidated metadata 作为唯一状态来源。

### 9.3 故障恢复边界

- RAM 接收中断：丢弃当前未完成内存文件，刷新现有订单链接后重取该资产；默认不承诺进程退出后的源字节断点续传。
- 一部分窗口写入但未提交：该组件不可见；重试重写该组件的完整预期窗口，不重写其他已提交月份。初版以资产为恢复粒度，不实现复杂的源字节块缓存。
- Zarr 完成且 commit 已落盘、catalog 尚未发布：依据 commit 重建索引，不重新下载。
- catalog 指向已提交数据但块损坏：本地摘要审计发现后标为不可用，按源身份重新获取并写独立修复 revision，校验后切换快照，不原地修改仍被旧快照引用的数据；不能用空 fill 冒充修复成功。
- POST 结果不确定：用请求记录和订单列表对账，不盲目创建第二单；订单名不是远端幂等保证。
- 链接过期：刷新原 order 的交付定位；源内容版本不同则开新 revision，不能把前后不同来源窗口拼成同一资产。
- 原订单交付已不可恢复、刷新也无可用源时：标记 `source_unavailable` 并报告受影响组件；不假定链接或历史源永久可用，不以缺失填充通过校验。若需要重新下单，重新列入明确的缺项计划和预算，不把它当作普通 GET 重试。
- 断电耐久性：原子 rename 不等于数据必然已刷盘。关键提交/快照需明确 flush/fsync 能力及平台限制；验收覆盖进程强退，另报告断电场景保证范围。

新数据完整持久化目标只有 Zarr，因此重试损坏组件可能需要网络重取。该成本要进入试验统计；不以隐藏本地 TIFF 缓存解决。

## 10. 身份、元数据与质量表

订单批次、科学观测、物理资产和 Zarr 位置分别建键：

| 实体 | 关键字段 |
|---|---|
| `logical_product` | series_id、profile、mosaic_id、quad_id、full_quad、processing_signature |
| `asset_revision` | product_key、asset_type、provider revision/提示、manifest摘要、实际摘要、size、grid_id |
| `order_products` | batch/request_hash、order_id、product_key、交付或缺失状态 |
| `component_commit` | revision_key、store/group/variable、year/month_slot、窗口/摘要索引、commit_id、校验版本 |
| `observation_snapshot` | month、active 图像/质量/来源组件、可用性、发布时间/来源时间范围、catalog snapshot |
| `membership` | plot_id、geometry hash、quad_id、研究/上下文角色及覆盖关系 |

资产 locator 是相对 Zarr 路径＋group/variables＋月份槽位，不再强制存在本地 source TIFF path。metadata 记录 `storage_mode=zarr_only`、`ingest_mode=memoryfile`、`source_file_checksum_verified`、`pixel_roundtrip_verified`、`raw_raster_retained=false`。legacy TIFF 是独立资产类型，不伪造路径。

源记录保留 provider 原始 ID 和命名月份；以明确映射把请求窗口、mosaic 标称期、源 first/last acquired、像元 sourcetrace 对应日期分开。未知传感器/UDM版本保留未知，早期 Global Monthly 可能混用来源，不能按年份强行指定 PlanetScope。

质量统计直接从已提交 Zarr 读取；保留 `quad_month_quality` 和 `plot_month_quality` 两层。完整表从所有 requested plot-month 左连接，缺失行不能消失。记录：

```text
plot_id, month, mosaic_id, source_revision, catalog_snapshot,
expected_area, valid_area, coverage_fraction, quality_known_fraction,
cloud_fraction, shadow_fraction, haze_fraction, clear_fraction,
status, missing_components, method_version, source_asset_keys
```

cloud 等比例的分母是研究区内有有效影像且质量已知的像元/面积，另报全样地覆盖与未知比例。不把整 Quad 云量代替样地云量，不把历史 `missing_image_or_udm2` 变成 0。当前像元中心法可作为版本化 legacy 口径；面积法需说明投影/面积权重，不把 EPSG:3857 面积直接当真地面面积。

缺质量的报告记录可以存在，但数值为 NA。图像与质量格网不一致时，原始层各自保持原生格网；派生 QA 若需映射类别，应明确方法并单独验证，不改原始数据。

W16 原定全时段表仍可发布到 `D:/PlanetScope_plot_validation/W16_007360/qa/monthly_quality_2016_2026.csv`，须标明实际来源/方法/快照与完成范围，不能混入未完成新架构结果。其用户提供的 2026-01 标签独立保存为参考标签；不能把 Basemap 月份自动认作真值采伐日期。

## 11. 首个试点和实验矩阵

### 11.1 用最小实测完成全流程

以 W16 007360 的原研究 polygon 与已确认的上下文范围选出真实 Quad 集合，不预设只需一块。选 2–3 个有权限的月份，包含目标事件附近的 2026-01；如数据可用，可先处理 2025-12 与 2026-02，再补 2026-01，以同一小批交付验证跨年和乱序补月。所有输入资产仅在 RAM，中间和最终文件系统都不得新增源 TIFF。

试点交付：多月完整 Quad 请求与 manifest、逐资产 RAM/字节指标、原生 Zarr、逻辑时间轴查询、样地质量表、像元无损证据、故障恢复结果。影像可以有云，不因质量筛选改变试验月份；历史附件缺失另选代表案例补测。

### 11.2 分阶段实验

| 实验 | 控制与操作 | 必须回答的问题 |
|---|---|---|
| E0 离线接口与故障测试 | 从内存生成 TIFF，通过本机 HTTP 返回，模拟慢流、错摘要、断流和过期链接；不创建源 TIFF fixture 文件 | 真实网络输入是否受控，是否偷偷落盘 |
| E1 2–3 月完整 Quad 共单 | 单资产 RAM 并发=1，manifest明确映射 | 多产品交付、质量/来源附件和本地归档能否正确接通 |
| E2 月份增量与恢复 | 01→03→02、跨年、新增更早年、重复运行、半组件失败、提交后目录发布前强退 | 是否仅增加缺项、时间有序、不重写旧像元、不重下已提交资产 |
| E3 空间共享 | 两个样地共享 Quad，再加跨边界样地 | 去重是否有效、样地范围是否完整、是否重复统计 |
| E4 内存与压缩 | 两种 chunk/shard 配置，1→2资产并发，已在RAM的同源输入顺序重放编码 | 峰值RAM、CPU、文件数、Zarr bytes和读取延迟的取舍 |
| E5 批大小 | 在预算内比较2–3/6/12月，记录实际Quad-month和源bytes | 订单减少是否改善总时间，是否加重失败补传或交付等待 |
| E6 历史与修订 | 缺UDM、不同波段/传感器、格网差异、同ID内容变化 | 缺测、schema变化和revision是否如实反映 |

同一源内存重放只顺序测试编码，不同时建立多份最终立方体；性能实验产生的候选 Zarr 输出放隔离试验目录并计入预算。远端重复订单不是默认 benchmark 手段；优先用不同待归档月份分配批次，报告来源复杂度差异，必要的重复对照须纳入试验数据预算。

测试源码在 PS-GRiTS 的 tests，临时输出放工作区 `.tmp/tests/psgrits/<run-id>/`，pytest 禁用 cache 或放专用目录。真实试点证据存正式 qa/run 目录，不能当作临时测试数据删除。

### 11.3 接受标准

1. 文件写入审计覆盖输出目录、配置缓存和进程临时路径；无新磁盘 TIFF、原始栅格字节缓存或 `.part`。检查写入行为，不只检查结束后的扩展名。
2. 每份源字节摘要/长度按 manifest 核验；缺供应方摘要显式降级记录，不伪造验证通过。所有源基础波段和 mask 的完整窗口读回一致。
3. RAM 峰值符合已配置预算及测得的开销容差；未知/超大资产会受控等待或失败，不落盘。
4. 新月只写目标月数据，补月不改变旧像元块摘要，跨年/更早年读出时间轴有序；重复执行不新增订单或像元副本。
5. 写入中强退不发布半成品；commit之后catalog之前强退可恢复发布；质量层失败不迫使主影像重新获取。
6. 不同月份、series、revision、grid 的同名 quad 不串数据；同一源在多个样地中只归档一次。
7. 质量报告保留所有请求月份和缺失状态，分母/口径可解释；来源与验证标签独立。
8. 报告真实已验证范围。离线 HTTP 测试、真实 Planet 试点、长期压力试验不能相互冒充。

## 12. 实施模块与顺序

尽量保留现有 CLI/API 客户端，拆分当前 fulfill 的职责；不再为新流程维护一套磁盘 TIFF 下载器。

| 阶段 | 拟改动 | 完成条件 |
|---|---|---|
| P0 数据契约与离线输入 | 新 inventory/streaming 接口、schema、RAM预算；现有记录只读导入 | 无TIFF内存接收＋摘要校验、稳定资产键、旧裁剪不会误命中 |
| P1 Quad catalog＋batch planner | 扩展 catalog，按mosaic聚合quad_ids，配置预算和预览 | 一个计划明确列出月份、Quad、资产、订单与复用关系 |
| P2 native Zarr writer＋commit | 参考S2原生窗口/格网/锁；年度月槽、无损读回、恢复 | 离线全生命周期通过，支持增量和历史补齐 |
| P3 多月 Orders 与内存 writer 接通 | 订单状态、manifest、链接刷新、背压、partial恢复 | 首个真实多月完整Quad批次零TIFF落盘完成 |
| P4 Zarr reader＋质量/来源查询 | 从提交快照拼接时间轴、样地窗口、QA | 多月/多样地不串归属，缺失表完整 |
| P5 调参与文档 | RAM/批次/chunk试验、参数化启动、README/技能更新 | 用实测选择默认值并清楚说明保证范围 |

P0/P2 可以先用内存源测试，不依赖用户 API key。P3 的首个真实试点必须同时交付 P4 的核对结果，不能让旧 TIFF QA 脚本处理新订单。首版不实现直接 Basemaps 后端、复杂源字节断点缓存、跨传感器重投影、自动删除旧 TIFF 或大规模盲下单。

未来 CLI 可表达 `plan → execute → status → audit → open/read`，标记 `storage=zarr_only`、`ingest=memoryfile`。命令名、参数与配置在实现时最终确定；当前不得给出可直接运行的新功能命令。

## 13. 调度和规模预算

独立配置：`batch_months`、`max_quad_months_per_order`、`max_order_bytes`、`max_inflight_orders`、`max_ram_bytes`、`max_asset_bytes`、`max_inflight_assets`、API节流、重试与codec并发。订单等待期间不占一个影像RAM槽位，任务成功后也不一次性预取整单。

```text
N = 去重后的目标(series, mosaic, quad, revision)数量
新增源传输 = 未提交资产的实际源bytes + 重试bytes
最终磁盘 = 已提交Zarr + 必要metadata/commit/QA + 保留的修订
峰值磁盘 = 最终磁盘 + 有界Zarr未提交/原子写开销 + 试验输出
```

没有“原始 TIFF＋Zarr”双份持久预算。原来小样地裁剪的 2–3 MB/月不能估算完整 Quad。下载速度要同时报告源 MiB/s、完成 Quad-month/h、订单等待/处理、解码/编码/读回、QA耗时、失败重取、复用次数及峰值RAM；旧已完成资产不计入本次下载吞吐。

按近年/早期、影像profile、质量附件和实际压缩率分层估算存储。用户已选完整 Quad 框架，样地分散时如实增大预算，不自动改回云端裁剪；同一Quad增加样地通常只增加索引和QA工作。Zarr相对压缩TIFF的比例及提速倍数均由试点给出。

## 14. 来源与已验证边界

本轮完成的是本地代码审查、官方文档核对和计划修订，没有开展真实多产品订单、无TIFF内存下载或Zarr故障试验。以下资料支持接口/库能力，RAM调度、年度月槽、事务协议及参数是本项目工程设计，不是 Planet 的服务保证。

- [Planet Orders Sources](https://docs.planet.com/develop/apis/orders/sources/)：Basemap quad_ids、订单类型与工具边界。
- [Planet Orders reference](https://docs.planet.com/develop/apis/orders/reference/)：多产品请求结构，实际账户组合仍待验证。
- [Planet Delivery](https://docs.planet.com/develop/apis/orders/delivery/)：manifest、COG与质量/来源附件、交付路径不可硬编码。
- [Rasterio MemoryFile](https://rasterio.readthedocs.io/en/stable/topics/memory-files.html)：内存文件的分段写入、打开与内存代价。
- [GDAL Virtual File Systems](https://gdal.org/en/stable/user/virtual_file_systems.html)：远端Range、缓存与输入行为。
- [Zarr arrays](https://zarr.readthedocs.io/en/stable/user-guide/arrays/)：无损codec、常规块和shard读写单位。
- 本地 `../src/psgrits/core.py`、`../tooling/audit_monthly_quality.py` 及 `../../S2-GRiTS/src/s2grits/` 的上述函数为实现审查依据。
