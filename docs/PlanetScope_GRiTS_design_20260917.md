# PlanetScope 接入 GRiTS 的数据获取、Zarr 与元数据设计

核验日期：2026-09-17。状态：设计方案，尚未实现客户端、调用账户 API、提交订单或验证真实 Planet 资产。

> 当前阶段调整：有限样地论文验证按 [下载计划 v3](PlanetScope_plot_validation_download_plan_v3_20260917.md) 执行：月度 Basemap 筛查、事件窗口 Scenes、polygon 裁剪 TIFF、保留交付 CRS。本文件下述“首期”是早期规模化设想；Zarr、统一格网和持续订阅均已暂缓，不是当前试点的前置条件。

> 范围修订：本文件主要针对 PSScene。涉及 Basemaps/Mosaics、ARPS、默认 CRS、下载切片及共同格网时，以 [产品/API/CRS/格网复审 v2](PlanetScope_product_API_CRS_grid_review_v2_20260917.md) 为准。6 km 是早期试点选项；v2补齐原点和分区契约，并为新建PSScene派生网格提出7.68 km选项。这里的单scene来源、uint16和UDM约定不能直接推广到ARPS或Basemap。

本方案依据本地 S2-GRiTS 当前源码、代表性输出元数据及 Planet 官方文档。用户给出的 `data/_pipeline/S2-GRiTS` 在当前工作区不存在，实际位置为 `data_pipeline/S2-GRiTS`。审阅时 S2-GRiTS HEAD 为 `3860369addbfdcf04a97aa8c267f4439b2d4e3f4`；工作树存在原有缓存文件和诊断目录，不等同于完全干净的发布版本。

尚未确定 AOI、历史年份、账户权益和存储环境，因此按“林业小区域长期监测、直接下载本地、保留逐景证据”设计。面积、时间、预算均由任务配置提供，不从当前论文路径推定生产范围。

## 1. 推荐决策

首期采用 **Data API 检索 → 本地订单账本 → Orders API → HTTPS 下载 → 逐景原始档案 → 固定 3 m 网格日尺度 Zarr → canonical Parquet**。

保留两个扩展入口：大批量持续任务用 Subscriptions 交付到 Bucket，再进入同一个本地入库接口；获得单独的 Analysis-Ready PlanetScope（ARPS）权益后，用独立产品适配器接入，不能与普通 PSScene 混存。

关键设计：

- 原始 SR、UDM2、JSON/XML 和交付清单长期保存，作为可重建事实层；临时下载缓存可清理，原始档案不可当缓存。
- 默认生成逐日质量择优 Zarr，所有原始场景仍可追溯。同日全部观测的对齐 Zarr 按研究需要启用；月合成也为独立派生产品。
- 地理网格、波段含义、时间语义、质量策略和处理版本都显式登记。
- 下载前去重；付费请求失败先查订单，不能直接重发 POST。
- Zarr 完成并验收后才进入正式目录；网络通知、文件出现或进程退出均不能单独代表完整。

```mermaid
flowchart LR
    A[AOI · 时间 · 权益 · 预算] --> B[Data API 检索]
    B --> C[SQLite 订单与资产账本]
    C --> D[Orders API]
    D --> E[HTTPS 暂存与校验]
    F[可选 Subscriptions] --> G[Bucket 或已验证的 S3 兼容存储]
    G --> E
    E --> H[不可变逐景原始档案]
    H --> I[固定网格 · QA · 日内择优]
    I --> J[3 m 日尺度 Zarr]
    J --> K[canonical Parquet]
    K --> L[扩展后的 GRiTS-Resolver]
    H --> M[可选全部观测 Zarr]
    J --> N[可选月合成与样地序列]
```

## 2. S2-GRiTS 已有逻辑与可复用边界

以下路径相对于 `../../S2-GRiTS/`，描述实际代码，不把配置占位当成已有功能。

| 维度 | 当前 S2-GRiTS | PlanetScope 的处理 |
| --- | --- | --- |
| 发现数据 | Earth Search `sentinel-2-c1-l2a`，按时间段、MGRS、场景云量搜索；`src/s2grits/stac.py:122` | 新建 Planet Data 搜索适配器，处理权益、资产就绪和发布阶段 |
| 下载 | 场景/资产两级并发，共享本地 COG 缓存；`asset_cache.py:47` | 文件级并发；一个 SR TIFF 含多个波段，不按逻辑波段重复下载 |
| 原生网格 | 10/20/60 m 独立组，严格核验 CRS、transform、shape；`zarr_writer.py:381` | 保留原始景网格；单独建立固定分析网格 |
| 存储 | 每变量 `(time,y,x)`；代表性输出为 Zarr v3，512 空间块 | 显式固定格式与依赖；日产品保留上述维度 |
| 提交 | 以 scene 为单位完成全部组，resume JSON 标记，失败裁去数组尾部；`zarr_writer.py:595` | 保留提交思想，改用不可变产品修订及目录发布，隔离读写 |
| 元数据 | canonical v7 核心字段，S2 扩展，路径相对数据根；`canonical_catalog_schema.py:23` | 共用核心字段及 grid hash 契约，增加独立 PS 扩展 |
| 物理量 | 保存 STAC `scale/offset`，不能据此认定 xarray 自动解码 | 明确 CF 编码及 decode round-trip，防止重复缩放 |
| QA | 场景级云筛选；SCL/CLD 保存为原始变量 | 新增 UDM 版本识别、像元掩膜及 AOI 有效覆盖统计 |
| 月度 | 月份是搜索分段；主包没有月合成实现 | 日产品与月产品另行实现、验收 |
| 读取 | resolver 按网格判断是否重投影 | PS 需要新的传感器、分片和时间适配器 |

审阅中的重要限制：

1. `docs/S2_GRiTS_design.md` 中的旧 collection 和全部上采样到 10 m 已落后于代码；以 README、`docs/NATIVE_IMPLEMENTATION.md` 及源码为准。
2. 当前工作流先缓存再让 writer 按 item ID 跳过，不能照搬到付费资产获取。缓存 TIFF 能打开也不等于内容完整或版本正确。
3. S2 去重仅按 item ID，跨次追加迟到景不保证全局时间有序，不能直接处理 Planet 同景重发布。
4. 现有追加回滚是恢复机制，不是无锁读者的事务隔离。预览失败可能出现在 Zarr 提交后、catalog 写入前。
5. S2 catalog 去重键未覆盖所有处理变体；其 normalization 会丢弃未声明的 PS 字段。应复用契约，不能直接把 PS 行传给原 writer。
6. 当前 `GRiTS-Resolver/src/grits_resolver/catalog.py:12` 仅列出 S1/S2；`resolver.py:14` 固定两种数据根，`:87` 只选一个 S2 store。新目录格式相近不代表已支持 Planet。

## 3. 对 API 架构的核验与取舍

| 路线 | 实际能力 | 本项目定位 |
| --- | --- | --- |
| Data + Orders + 本地拉取 | Orders 未指定云交付及 hosting 时，通过 GET order 提供临时签名下载 URL | 首期默认；只需服务器主动出站 |
| Subscriptions + Bucket | PSScene 自动匹配、处理并交付；本地拉取落地资产 | 有持续大规模需求和相应权益时使用 |
| Subscriptions + Webhook | Webhook 通知匹配/交付事件；不能替代交付目的地 | 可选通知加速，仍定期对账 |
| Subscriptions + S3-compatible | 当前官方支持，需验证 endpoint 兼容性和可达性 | 已有成熟私有对象存储时评估 |

PSScene catalog subscription 不支持仅 results 的订阅，也不提供普通直接下载交付；可使用云存储或 Planet hosting。Orders 的默认下载路线适合本地。依据：[Subscriptions delivery](https://docs.planet.com/develop/apis/subscriptions/delivery/)、[Subscriptions mechanics](https://docs.planet.com/develop/apis/subscriptions/mechanics/)、[Orders mechanics](https://docs.planet.com/develop/apis/orders/mechanics/)。

Webhook 是 best-effort 通知，应快速持久化事件后返回成功，随后回查 API。官方列出了 HTTPS/HTTP Basic Auth，未查到可依赖的原生 HMAC 签名契约；不要编造 signature header。无 Webhook 也能实现可靠自动化。依据：[Subscription notifications](https://docs.planet.com/develop/apis/subscriptions/notifications/)、[Order notifications](https://docs.planet.com/develop/apis/orders/notifications/)。

云端拉取默认使用 `rclone copy` 或等价的只增量复制，不采用具有删除传播语义的无约束 `sync`。Bucket 中只读到部分文件时保持 staging，待清单或预期资产集校验完再入库。S3 ETag 不能一概当作 MD5。

## 4. 产品选择

| 产品族 | Orders bundle | 必需主要资产 | 使用场景 |
| --- | --- | --- | --- |
| PSScene 8b SR | `analytic_8b_sr_udm2` | `ortho_analytic_8b_sr`、`ortho_analytic_8b_xml`、`ortho_udm2` | 近期林业监测默认，保留红边等额外波段 |
| PSScene 4b SR | `analytic_sr_udm2` | `ortho_analytic_4b_sr`、`ortho_analytic_4b_xml`、`ortho_udm2` | 历史补齐、仅 RGB/NIR 的任务 |
| ARPS | 不套用上述 Orders bundle | 独立 SR/QA/STAC 产品契约 | 已购买此产品，优先需要稳定长时间序列 |

前两者 `item_type=PSScene`。Subscriptions 使用资产名，Orders 使用 bundle 名；`surface_reflectance` 不是这里可直接替代的 bundle 参数。依据：[Product bundles](https://docs.planet.com/develop/apis/orders/product_bundles/)。

8 波段不能覆盖所有历史传感器和年份。4b、8b、不同仪器代际、harmonized 和未 harmonized 产品使用不同 collection/product_variant，不静默 fallback。普通 PSScene SR 与 ARPS 也必须分开。

SuperDove 8b 固定映射为：`1 coastal`、`2 blue`、`3 green_i`、`4 green`、`5 yellow`、`6 red`、`7 red_edge_1`、`8 nir_narrow`。这是物理语义别名；同时保存 provider band index、instrument 和光谱响应信息。旧 PS2 的 NIR 单独命名 `nir_ps2`，不能硬映射成 B8A。PlanetScope 无 SWIR，不填造 `swir_1/swir_2`，不直接复用要求 SWIR 的 NBR/NDMI。波段来源：[PlanetScope](https://docs.planet.com/data/imagery/planetscope/)。

ARPS 当前为经过几何、辐射一致性处理的 3 m、4 波段产品，有独立 QA 和像元来源信息；属于另一条值得询价的路线，不能当作普通 SR 的免费开关。若用于扰动事件日期验证，还应评估其时间处理对突变响应的影响。依据：[ARPS v1.1 specification](https://docs.planet.com/data/imagery/arps/techspec/v1-1-0/)。

## 5. 获取流程与增量完整性

### 5.1 上线前检查

使用环境变量或系统凭据库提供 `PL_API_KEY`，不写入代码、Git、普通日志或 Parquet。先检查 AOI 与时间权限、4b/8b/SR、Orders/Subscriptions 权限、额度类型及余量。能检索到 scene 不等于拥有该资产的下载权益。

AOI 统一为 EPSG:4326 GeoJSON，并记录原始几何、经纬度顺序、面积算法、几何 hash 和版本。影像获取范围与研究统计范围分别命名：`delivery_aoi` 与 `analysis_aoi`。需要配准/重投影边缘余量时显式加 buffer，纳入面积预算，不自动扩大授权范围。

### 5.2 检索和筛选

- 历史检索按月分批，时间区间统一为 `[start,end)`，完整遍历分页后才标记该段完成。
- 前向同步建议每 6 小时运行，回看最近 14 天；这些是初始工程参数，不是 Planet 的延迟保证。
- 同时维护 `acquired`、`published`、`updated` 和本地查询完成水位。对历史范围中的新发布/重发布条目单独检查，不能只搜最近拍摄日期。
- 保存“已发现但 SR/UDM 尚未就绪”的条目并重试；否则先筛掉资产不全场景再推进水位可能永久漏景。
- 每周对任务时间范围按块对账；很长档案分轮覆盖，并记录完成水位。14 天回看不能覆盖任意长的迟发/重处理。
- 研究档默认 `finalized`；尚未达到该阶段的已发现场景也进入等待/重查，不能筛掉后永久推进水位。Data API 映射为 `publishing_stage` StringInFilter，Subscriptions 映射为 `source.parameters.publishing_stages=["finalized"]`。需要更快预警时另建 provisional 产品并允许后续修订，不混入已冻结研究版本。

Data API 的 `cloud_cover` 为 0–1，不能把 S2 的 20 直接传过去。单个 AssetFilter 的多项为 OR；要求 SR 与 UDM2 都有，应两个 AssetFilter 放入 AndFilter，或逐项验证。依据：[Item search](https://docs.planet.com/develop/apis/data/item-search/)。

默认用宽松场景云量（例如 0.8）减少“小 AOI 很清晰却因整景多云被排除”的损失，再做 AOI 内 QA；受预算约束时可收紧为 0.2，但应接受有效观测损失。两者都只是起始策略，需要试点比较，不存在通用最优阈值。场景相交、AOI 被覆盖、覆盖区晴空是三个不同指标：

```text
footprint_coverage = area(scene ∩ analysis_AOI) / area(analysis_AOI)
clear_fraction_covered = clear_pixels / covered_pixels
clear_fraction_aoi = clear_pixels / all_AOI_pixels
```

不同 CRS 下的面积/像元权重计算方法要固定；不能把经纬度平方当平方米。小幅相交景可保留为拼接补充，不设“每景必须覆盖整个 AOI”的默认门槛。

### 5.3 下单与下载

1. 先查本地原始档案、pending 订单和账本，完成去重、资产权益与预算核验。
2. 从 10–50 scenes/单开始；同单产品族、clip 几何与工具参数一致。官方当前最多 500 items/单，不把上限当推荐批量。[Orders overview](https://docs.planet.com/develop/apis/orders/)
3. 默认保留 scene 边界，不用 Planet mosaic 合并场景。可按冻结的 `delivery_aoi` clip，保存裁前和裁后几何；只有小范围且额度允许时下载整景。
4. SR、UDM、XML/JSON 作为一套资产请求。配置 COG 输出时记录工具链；原始档案保存的是“收到的交付资产”，不冒称未经 Planet 处理的原始传感器数据。
5. POST 前写入本地意图与 request fingerprint。若请求超时，进入 `submission_unknown`，先列举/读取服务端订单匹配请求，再决定是否重试。不假设服务端自动幂等。
6. 等待订单；部分成功按每个 item/asset 核对，仅补缺失部分。永久参数错误、无权限、额度不足与临时网络错误分开处理。
7. 签名 URL 只在下载阶段使用，失效后重新 GET order 刷新；不将临时 URL 作为永久 asset ID。
8. 文件写 `.part`；Range 续传验证 Content-Range、长度及对象身份，服务端不支持时重新下载。
9. 依据交付 manifest 验大小和可用校验和，计算本地 SHA-256，再校验 TIFF 所有实际数据块可解码、band 数、CRS、transform 和 SR/UDM 共网格。
10. 同一资产集全部通过，才提交到 `raw/`；低质量场景记录其状态，而不是伪装为下载失败。

Orders 的 manifest 最后交付；出现后仍应验证其列出的全部文件，并核对请求的必需资产。裁剪可能改变交付元数据，故另存发现时的 catalog JSON。辅助文件存在但 SR 缺失不能判成功。依据：[Orders delivery](https://docs.planet.com/develop/apis/orders/delivery/)、[Orders tools](https://docs.planet.com/develop/apis/orders/tools/)。

### 5.4 后续切换订阅

订阅请求与 Orders 共享产品、AOI、QA 和原始资产验证/入库契约；新增订阅 source/filter、创建/更新/结束管理、结果分页对账及交付适配器。明确 `time_range_type="acquired"`，发布/更新仍作独立对账。可使用 `clip → cloud_filter` 按裁后质量筛选，但先核实账户支持及配额计算；不要把该 Subscriptions 工具直接放进 Orders 请求。[Subscriptions tools](https://docs.planet.com/develop/apis/subscriptions/tools/)

同一 item 在订阅中通常只交付一次，修改 filters/tools 不会重交既有 item。需要修订检测和补单路径。Webhook 收到 `delivery.success` 后仍核对实际对象与结果接口。[Subscription sources](https://docs.planet.com/develop/apis/subscriptions/sources/)、[Subscription updates](https://docs.planet.com/develop/apis/subscriptions/mechanics/)

## 6. 状态与去重：一个 SQLite 账本足够起步

SQLite 放本机可靠磁盘，由一个调度进程管理写事务，定期做一致性备份；不把 WAL 数据库放在任意共享网络盘。首期不需要 Kafka、Redis 或微服务。

建议表：`scenes`、`orders`、`order_items`、`assets`、`products`、`checkpoints`。几何/研究目录用 Parquet，运行状态用 SQLite，各有明确职责。

```text
discovered → waiting_assets / eligible / rejected
eligible → planned → submitted → processing → delivered
delivered → downloading → verified → raw_committed
raw_committed → cube_staged → validated → catalog_committed
```

另设 `submission_unknown`、`retryable_failure`、`blocked_entitlement`，记录错误原因和下次重试时间。

身份分层：

| 身份 | 建议内容 |
| --- | --- |
| scene identity | provider + item_type + item_id |
| source revision | 更新元数据、资产版本信息及最终资产内容哈希；未知版本先用临时 revision |
| delivery identity | source revision + bundle + normalized delivery AOI + Planet tools + delivery recipe |
| request fingerprint | 稳定排序的 input identities + 请求语义；不含 API key、临时 URL 和运行时间 |
| analysis recipe | grid definition + analysis AOI hash/栅格化掩膜规则 + band mapping + QA/配准/重采样/合成策略 + 代码版本 |
| product revision | analysis recipe + 实际输入资产哈希集合 + source table hash |

`updated` 变化是检查信号，不直接等同影像像元改变。下载校验哈希决定最终内容身份。多个 AOI 重叠时优先复用可覆盖需求的已验证资产；不同裁剪内容不能仅凭同一 item_id 相互替代。

预算同时计算“已用量 + 已提交未完成订单的本地预留”。设置面积、并发订单、日下载字节和磁盘余量上限。下载 GB 是工程控制，不能冒充 Planet 合同计费单位；预估和实耗分别保存。账户真实权益与计费以产品及合同为准。[Quota API](https://docs.planet.com/develop/apis/quota/)

## 7. 空间组织：原始景与固定分析网格分开

PlanetScope 场景覆盖范围和网格不固定，不具备 S2 MGRS 原生景直接堆叠的前提。3 m 是标准正射产品像元间距，也不等于各代传感器原始 GSD 或已达到亚像元配准。依据：[PlanetScope imagery specification](https://assets.planet.com/docs/Planet_PSScene_Imagery_Product_Spec_letter_screen.pdf)。

建议采用固定 UTM 网格，初始子块边长 6,000 m，对应 2,000 × 2,000 个 3 m 像元。只建立与 AOI 相交的子块，不默认下载和展开整个约 100 km 级 MGRS 区域。MGRS 作为父级空间检索/关联字段，不冒称 Planet 官方瓦片。

网格冻结顺序：

1. 分 UTM zone/hemisphere 建网格；跨区 AOI 拆分，保存去重边界规则。
2. 如果有合适的 S1 30 m 参考网格，选一个明确版本及方向/轨道作为几何参考，将其像元边界细分为 3 m。不要随运行选择“最优轨道”更换参考。
3. 否则以声明的 UTM 原点和 3 m 格网建立；保存完整原点，之后新增 AOI 仍使用同一规则。
4. 固定 CRS WKT/EPSG、Affine 顺序、左上外边界、分辨率、尺寸、pixel-is-area、像元中心 x/y、网格版本及 hash。
5. 复用 GRiTS grid hash 的确切算法，包括 tile 标识、标准化 CRS、变换、宽高和分辨率；不能另写“看起来类似”的 hash。

3 m 与 30 m 的 grid_id 必然不同；通过 `reference_grid_id` 表示派生关系。同 CRS 不代表网格相同，坐标一致也不等于地物已精确配准。

SR 默认一次性从交付景重投影到分析格网；QA/类别/来源索引使用 nearest。SR 可用 bilinear，但应先在源像元上屏蔽无效值，避免云边缘参与插值，并保存有效权重规则。若启用几何精配准，应尽量将校正与重投影合为一次采样。

## 8. 目录、Zarr 与来源追踪

```text
PS-GRiTS-dataset/
├── dataset.json                       # schema、根级配置与固定策略
├── grids.parquet                      # 不变网格定义
├── aois.parquet                       # 几何、版本、AOI/网格关联
├── catalog.parquet                    # 当前已提交分析产品入口
├── raw_catalog.parquet                # 逐景资产清单，无运行中条目
├── raw/PSScene/{yyyy}/{mm}/{item_id}/{delivery_revision}/
│   ├── *_SR*.tif                      # 实际交付的 SR
│   ├── *_udm2.tif
│   ├── source_item.json               # 发现时原始目录元数据
│   ├── delivered_metadata.json
│   ├── metadata.xml
│   └── receipt.json                   # 资产hash、请求hash、order/订阅来源
├── provenance/deliveries/{delivery_id}/
│   ├── request.redacted.json
│   ├── manifest.json                  # 有此交付清单时原样保存
│   └── results.redacted.json
├── tiles/{tile_id}/{analysis_aoi_hash}/{product_variant}/{yyyy-mm}/{revision}/
│   ├── daily.zarr/
│   │   ├── time, time_bounds, x, y, spatial_ref
│   │   ├── coastal, blue, green_i, green, yellow, red, red_edge_1, nir_narrow
│   │   ├── valid_data, qa_flags, udm_confidence
│   │   └── source_index, n_obs
│   ├── sources.parquet                # 索引固定，与Zarr同一次发布
│   └── product.json                   # 配方、输入、检查与提交收据
├── history/{catalog_revision}.parquet  # 冻结的历史目录
└── staging/                           # 仅未发布产品，不供分析读取

PS-GRiTS-ops/                          # 与事实数据分开，可配置独立高速盘
├── state.sqlite
├── downloads/
└── logs/
```

这里的 `receipt.json`、数据库和原始清单都有恢复/追溯用途，不是为每个阶段重复生成多个摘要。不同文件中的相同状态不能各自作为权威；raw 收据证明文件版本，product 收据证明分析产品，catalog 指定当前可读取版本。

### 8.1 默认日产品

- 变量维度 `(time,y,x)`；一个变量一个数组。
- `time` 为 UTC 日开始标签，`time_bounds` 为该日 `[00:00,next 00:00)`，并非传感器实际拍摄时刻。
- 每个已完成发现/交付对账的配置内日期都占一个时间位置，包括无影像日。确认无覆盖观测时为明确 fill，`n_scenes=0`、`valid_fraction=0`、`data_status=no_observation`；有场景但全部被 QA 排除时为 `no_valid_observation`，仍保留实际候选数。`status=complete` 仅表示该产品处理完成。
- 查询失败、缺权限、资产尚未就绪和下载不完整不得标成 no_observation。这些日期仍为 pending；如需发布部分产品，明确 `completeness=partial`、缺失源列表与查询截至时间，研究默认读取器排除 partial。
- 全月第一次发布只包含已到的业务日期，不预写未来日期为“已完成”。后续新日或迟到景生成新 revision。
- 先按产品声明的 as-of 截止时间确定每个 scene 的最新合格 source revision，再对同 revision 的重叠 delivery clips 去重；不让同景旧版本参与质量竞赛或重复增加观测数。已知新版尚未下载/验证的缺口应记录在完整性状态中。
- 同日同像元按照版本化排序选择有效观测：可用性 → clear confidence → view angle 等质量指标 → 时间 → item_id 决定性打破平局。阈值和缺失属性处理均显式配置。
- 同一像元的所有光谱波段与所带 QA 必须来自同一 source；不对各波段独立择优。
- `source_index` 为 uint32，0=无来源，正整数对应同 revision 的 `sources.parquet`。源表保存 item、revision、acquired UTC、instrument、原始路径/校验和、交付与分析处理信息。
- `n_obs` 是该日可用独立观测数。重叠相邻 scene/同 strip 不能随意算成多个独立过境；需先定义 exposure/strip 去重规则，同时可另记候选 scene 数。

### 8.2 编码与分块

首选 SR 使用 **uint16 packed CF**：`scale_factor=0.0001`、`add_offset=0`，源资产检查确认 0 为 nodata 后显式 `_FillValue=0`。反射率已缩放的读取接口不得再除以 10,000。重投影计算使用 float32，编码回整数时量化误差和越界行为有测试；不静默截断到 0–1。若实际产品包含负值、有效 0 或超出可编码范围，使用独立 float32/NaN 编码变体，不能丢值迁就 uint16。

编码方案在创建分片前冻结，并纳入 product_variant/processing signature；不能写到某一日才临时改变 dtype 或 nodata。标定比例依据真实 SR 产品元数据核验，不沿用 S2 Collection 1 的 offset。

QA 的 0 常为合法 false 值，不可统一声明 `_FillValue=0`。`valid_data` 和 `source_index` 单独定义缺失。UDM 原始八通道永久存在于 raw；日产品 `qa_flags` 使用独立且版本化的内部 bit schema，并保留置信度及源表中的 UDM 版本。

显式 `zarr_format=3`，在环境锁文件中固定经过测试的 zarr/xarray/numcodecs 组合；CF grid mapping、维度名、坐标单位都写明。v3 的存储 `fill_value` 与 CF `_FillValue` 不应混为一谈。[xarray I/O](https://docs.xarray.dev/en/stable/io.html)

从 `(1,512,512)` chunks 开始试点，并比较 `(1,1024,1024)` 在本地磁盘的写入、读窗和小文件开销。512² 的 uint16 chunk 约 0.5 MiB，这是迁移起点而非声称最优。压缩先用固定 Zstd 配置。仅在试点显示小文件瓶颈时加 v3 sharding；注意写入冲突应按 shard 而非内部 chunk 管理。[Zarr performance](https://zarr.readthedocs.io/en/v3.2.0/user-guide/performance.html)

### 8.3 可选全部观测与月产品

确需同日多次观测或逐景算法时，另建 `observations.zarr`，维度 `(obs,y,x)`，附 `acquired(obs)`、`scene_id(obs)`、`source_revision(obs)`。obs 为稳定唯一身份，不用日期或 timestamp 去重，也不伪造时间微秒以避免重复。该产品需要独立读取适配器。

月产品只由已通过 QA 的输入生成，保存方法、时间边界、`n_obs`、有效覆盖和来源列表。median 不能声称单一像元来源；若需同源光谱向量，用 medoid 并保留来源索引。为扰动日期分析保留 daily/raw，不用月合成替代高频事实。

## 9. 元数据契约

三种元数据各司其职：SQLite 管流程与订单，JSON/XML 保存供应商事实，Parquet 管分析发现。源 JSON 是 Planet Data GeoJSON-like 对象，不直接冒称标准 STAC；如请求 Planet 的 STAC 元数据，仍保存版本并显式转换。[Orders STAC](https://docs.planet.com/develop/apis/orders/delivery/#stac-metadata)

| 层 | 必需字段组 |
| --- | --- |
| 原始 scene/asset | provider、item_type、item_id、instrument、satellite_id、strip_id（如有）、source revision、asset type、band index、dtype、nodata、scale/offset、source CRS/transform/shape、original footprint、delivered footprint、acquired/published/updated、publishing_stage、quality_category、UDM version、scene cloud 字段、SR correction header、SHA-256、size、相对路径 |
| 获取收据 | order_id/subscription_id/result_id、request fingerprint、delivery AOI hash、Planet tools、bundle、下载/验证/提交 UTC、manifest path、权限/配额核验引用；凭据与签名URL脱敏 |
| 分析产品 | product_id、collection_id、sensor=planetscope、product_type、variant、revision、grid_id、reference_grid_id、AOI version/hash、temporal_semantics、time_bounds、as_of、completeness、缺失源列表、input fingerprints、QA/配准/重采样/合成策略、source table hash、software version、processing signature |
| 质量指标 | footprint_coverage、clear_fraction_covered、clear_fraction_aoi、n_scenes、有效观测数、配准误差/单位/参考、覆盖缺口原因；阈值与分母定义 |

canonical catalog 保持 v7 核心列，并声明 `ps_extension_version=1`。PS 无意义的雷达字段如 track/flight_direction 设 null，不填虚假的 S1 值。新增 `product_id`、`revision`、`time_index`、`source_table_path`、`aoi_id`、`aoi_hash`、`instrument_family`、`qa_policy_id`、`data_status` 等列；具体字段由 PS 自己的显式 schema 管理。

默认 daily catalog 粒度为“一 tile × analysis AOI × 一日 × product_variant × revision”，指向相应月分片和 time_index。逻辑主键为 `(collection_id,tile_id,grid_id,analysis_aoi_hash,product_variant,datetime)`，历史唯一键再加 revision。两个 AOI 即使共用同一 6 km 网格，其掩膜产品也不能互相覆盖；原始交付资产可以复用。当前目录只保留 active complete revision；历史目录与文件继续保留，防止下游把所有修订重复拼接。

grid hash 只描述空间身份；processing signature 描述处理配方；source fingerprint 描述具体输入版本，三者不可互相替代。源表和 Zarr 同时冻结，source_index 不随 catalog 排序重新编号。

## 10. QA 与林业时间序列要求

UDM2.1 仍有 8 个通道；其中 heavy haze 通道保留但恒为 0，haze 语义与 UDM2.0 不完全相同。版本必须跟随资产保存，缺 UDM 不能当作全晴空。保守 clear 策略用 clear、unusable 位、有效范围共同判断；confidence 是模型置信度，不是保证正确的比例。[Usable Data Mask](https://docs.planet.com/data/imagery/udm/)

默认不把 cloud_cover<20% 当像元质量保证；不让小 AOI 的清晰像元被场景均值系统性排除。保留 QA 原值，掩膜策略版本化；对 cloud/shadow 边缘的膨胀距离由真实样地试验决定。

几何网格相同与地物配准精确是两个验收条件。对小林班、林缘和采伐斑块，测量稳定地物上跨期残差；无法达到项目阈值时标记、精配准或退到较粗分析尺度，不直接解释为扰动。记录 reference ID、shift/模型、误差与重采样次数。

跨代传感器和跨 S2 的光谱别名仅便于读数据，不代表反射率等价。需要归一化时另建 product_variant，保存训练/参考时期和算法，不能覆盖事实档案。S1 30 m 与 PS 3 m 联合分析时，SR 默认有效面积加权聚合到 30 m，输出 valid_fraction；类别层用明确的类别聚合规则，不能一律 bilinear，也不把 S1 上采样当新增细节。

针对 Windowed CUSUM，区分 acquisition time、daily label 和算法合成时间；保留缺测原因与不规则时间间隔，不能把云/无覆盖的 0 当作反射率下降。回溯验证可用 finalized 数据；模拟在线告警时只能使用当时已交付数据和冻结版本，防止未来修订或未来参考信息泄漏。

## 11. 迟到、重处理、故障恢复和发布

月分片按 `grid × analysis_aoi_hash × product_variant × month` 管理，每个分片单 writer，锁绑定规范化实际路径；同一目标不能因不同 logs 目录而获得两把互不相干的锁。

迟到 scene 或内容更新只标记涉及 tile/month 为 dirty。小 AOI 首期直接重建受影响月分片；规模增大后再根据测量优化 chunk 复用，不提前引入复杂原地更新。

发布顺序：

1. 冻结输入资产及配方；在同卷 staging 中完成新 Zarr、source table 和 product receipt。
2. 检验数组、时间、来源、数值和空间契约，完成读回。
3. 将完整 revision 目录移动到新的唯一正式路径，不覆盖旧路径。
4. 在 catalog 锁内读取最新目录、合并本次产品行，将受影响月分片的所有日行一起切换到新 revision。先写出并校验不可变 history 快照，再用相同内容的临时 Parquet 原子替换正式 catalog；这次替换是唯一发布点。失败遗留的未激活 history 可保留待对账。不能只更新迟到景对应一天而留下同一分片的混合来源表。
5. 最后更新账本 catalog_committed。若在 3/4/5 间崩溃，用 product receipt 与实际 catalog 对账修复；不重新订购。

Zarr 的多个文件本身不是一个原子事务；原子性边界是“不可变 revision + catalog 指向”。上述目录操作仅针对验证过的本地文件系统；对象存储使用不可变 keys 和具有条件更新的 manifest/pointer。读取者固定一次 catalog 快照，不扫描 staging，不在同一分析中混用修订。

## 12. 容量与运行参数

光谱理论体积：`面积(km²) × 1e6 / 3² × 波段数 × bytes/value × 有效存储时次`。下表是每天一帧、365 天、uint16、未压缩且仅光谱变量，不是配额或实测磁盘预测。

| 面积 | 4b / 年 | 8b / 年 |
| --- | ---: | ---: |
| 1 km² | 0.324 GB | 0.649 GB |
| 100 km² | 32.4 GB | 64.9 GB |
| 1,000 km² | 324 GB | 649 GB |

float32 为上述两倍。QA、来源索引、原始逐景档案、重叠覆盖、空块布局、压缩率和历史修订另外计算。整景下载通常显著大于小 AOI 栅格估算。试点测量“下载字节/覆盖面积/scene、每月生成字节、文件数、读窗耗时、构建耗时”，再规划生产磁盘；至少为在途订单与一次受影响分片重建保留空间。

保守初值：订单并发 1–2、下载文件并发 2–4、每个目标分片 writer=1。遇 429 依官方 Retry-After/退避处理；401/403 和非法参数不无限重试。[Rate limiting](https://docs.planet.com/develop/rate-limiting/)

Windows 用任务计划程序启动一次同步周期并设不可重入锁；Linux 用 systemd timer。进程退出码、最后成功查询水位、pending 订单、缺失资产、catalog 发布时间和磁盘余量一起用于监测。

## 13. 配置草案

下面是拟实现的内部配置，不是可提交给 Planet 的请求，也不是现有 S2-GRiTS 可执行配置。API adapter 负责把它转换成不同 API 的合法字段。

```yaml
schema_version: psgrits-design-v1
mode: orders_poll
auth:
  api_key_env: PL_API_KEY
roi:
  delivery_aoi: ./aoi_delivery.geojson
  analysis_aoi: ./aoi_analysis.geojson
  aoi_version: v1
time:
  start_utc: null                 # 实施前填写
  end_utc_exclusive: null         # 历史上界或前向任务约定
source:
  item_type: PSScene
  instrument_family: PSB.SD
  bundle: analytic_8b_sr_udm2
  required_assets: [ortho_analytic_8b_sr, ortho_udm2, ortho_analytic_8b_xml]
  publishing_stage: finalized
  scene_cloud_cover_max: 0.8      # 试点参数，范围0–1
  quality_category: standard
  allow_product_fallback: false
acquisition:
  poll_hours: 6
  acquired_lookback_days: 14
  reconcile_task_archive_days: 7
  batch_items: 20
  concurrent_orders: 1
  download_workers: 4
  order_clip: true
  retain_raw: true
  quota_limit: null              # 根据合同填写；未知时不启动生产下单
  daily_download_bytes_limit: null
  minimum_free_bytes: null
grid:
  definition_file: ./grids.parquet  # 先生成、审阅并冻结
  resolution_m: 3
  tile_side_m: 6000
products:
  daily: true
  observations: false
  monthly: false
  day_boundary: UTC
  include_empty_past_days: true
qa:
  policy_id: strict_clear_v1
  require_udm: true
  retain_original_udm: true
zarr:
  format: 3
  chunks: [1, 512, 512]
  sr_encoding: uint16_cf_1e4_if_validated
  partition: month
  update_policy: immutable_revision
  source_index: true
output:
  dataset_root: null
  operations_root: null
```

## 14. 实施顺序与验收

**阶段一：账户和一个 AOI 小试点。** 先做只读权益/检索及 dry-run，确认产品名、覆盖量和预算；之后按明确预算做一个小订单。建议覆盖一个月、至少同日多景、云多和清晰场景；另从历史期选一个 UDM/仪器差异样例。若要检查网络恢复，应使用已订购文件，不为故障测试重复付费。

**阶段二：本地完整闭环。** 实现 config、Planet adapter、SQLite ledger、download/verify、raw registry、grid、QA、daily writer、catalog/audit。每个模块围绕真实契约，不先构造通用多云框架。

官方 Python 分发包名为 `planet`，当前文档提供 `from planet import Planet` 接口。实施时固定通过验收的 SDK 版本，不把概念代码中的导入方式当已验证程序。[Planet SDK guide](https://planet-sdk-for-python.readthedocs.io/en/latest/python/sdk-guide/)

**阶段三：GRiTS-Resolver 扩展。** 增加 Planet sensor/collection、PS 波段能力、tile 空间相交、多个年月分片选择、显式 time_index、source table 查找、CF 解码与掩膜。3→30 m 提供有效面积加权聚合和分母；不沿用当前“非 S1 即 S2”分支。全部观测 obs 另设读取接口。

**阶段四：长期自动化。** 通过回填、重复运行和故障恢复验收后部署定时同步；根据实测数据量和权益决定是否加 Bucket/Subscriptions。Webhook、ARPS 和 v3 sharding 都按实际收益添加。

最低验收项：

1. 相同任务连续运行不重复提交订单、不重复计入产品；POST 超时能识别未知提交并完成对账。
2. 下载链接过期、断网、部分订单完成、分页失败都不会被当成完整成功。
3. SR/UDM manifest/hash/全块可读检查通过，原始版本可回查；日志不泄漏 key 或签名 URL。
4. 3 m grid 与静态 x/y/CRS/transform 一致；不同轨道参考不被隐式替换。
5. 已知像元从原始 DN 经解码、QA、重投影/择优到 Zarr 的数值可追踪；CF round-trip 不重复缩放，QA=0 不误屏蔽。
6. 同日两景正确择优且所有波段同源；source_index 能找回准确 item/revision/acquired。
7. 注入迟到历史景或源版本变更后，只更新受影响产品；旧 catalog 快照仍能复现原结果。
8. 在 staging、revision 就位、catalog 替换、账本提交之间分别中断，恢复后分析读者看不到半成品。
9. tile 边界、跨 UTM、AOI 外、无数据日和云遮挡均有确定结果；覆盖统计分母正确。
10. 最少一个 PS→S1 30 m 实际读窗与一条样地时间序列通过验收；报告几何残差与有效覆盖，不仅报告任务退出码。

实施所需输入为 AOI、日期范围、账户产品权益/额度、期望更新频率和存储根目录。API key 使用本地秘密配置即可，不需要粘贴到对话或写入方案。

## 15. 完成范围

本次已完成 S2-GRiTS 获取/缓存/写入/目录/恢复机制审阅、现有 resolver 适配边界检查、Planet API 一手文档核验及本设计。未修改 S2-GRiTS 或论文文件；尚未安装 Planet 客户端、进行账户认证、下单、下载或验证收费数据。所有吞吐、压缩率、质量阈值及真实权益在试点中确认。
