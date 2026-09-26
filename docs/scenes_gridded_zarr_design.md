# PlanetScope Scenes 格网时序 Zarr＋Parquet 优化方案

日期：2026-09-26。状态：**已实现 P0/P1、区域格网准入、下载后可选建库、邻域读取和面积基础；真实 SR8 cube 的存储、采样一致性与重放验收已通过，跨期配准和下游科学精度仍待验收。** 本文保留设计合同及实施前审查，并标明当前落地范围。按用户要求采用 Ponytail 原则：复用现有归档、Rasterio/GDAL、Zarr、PyArrow 和 SQLite，不重建下载器，不预先引入分布式计算框架。当前 CLI、Python 接口和准确物理结构见 [运行指南](scenes_cube_usage.md)。

**执行方案与实施：** 在既有 [格网与下游分析评审](scenes_grid_downstream_review.md) 基础上，核对 GF-GRiTS 提交 `664a672aa296bad8c8820fa27030fba9f11a148e`，吸收原生/派生分层、分带、核心唯一归属和按需邻域的约束。主分析格网与 Quad 对照格网的用途分开；按用户新增要求接入 `scene-fetch --cube-output`，也保留只下载 TIFF 和以后独立建库的路径。[第 11 节](#11-阶段测试与验收门槛) 区分离线实现、真实存储验收与科学精度验收；分别见 [离线执行回执](evidence/scenes_grid_workflow_execution_20260926.md) 和 [DRC 真实数据回执](evidence/scenes_drc_real_validation_20260926.md)。

## 1. 结论与本轮范围

1. **不能断言 Planet 没有半年、年度 Basemap。** 当前 Key 的完整可见目录没有返回这两类合成产品；本轮查询没有位置或日期过滤，且已交叉检查分页和全部 series。历史 NICFI 确有半年 Basemap。年度发布、每年更新一次、全年影像合成是不同含义，必须保留原始产品证据。
2. **PlanetScope Scenes 可以合理格网化。** 原始 Scene 没有统一瓦片边界，不妨碍在交付后重投影到固定目标格网。TIFF＋SQLite＋Parquet 保留为来源归档层；本轮已增加独立 Zarr 派生库。
3. **主分析库采用固定区域 UTM 3 m 格网；严格 Basemap Quad 作为显式选择的对照产品。** EPSG:3857 可以存储米级数据，但投影米不等于恒定地面米，不作为默认定量分析格网。两个派生产品分别存储，均直接追溯同一份原始 TIFF；逐像元空间对齐不代表波段、辐射或采集时间可比。
4. **全球统一组织不等于全球单一投影。** 可统一格网规范、索引和接口，按 UTM 分区落地；不能保证全球原始成像分辨能力、地面像元面积和光谱响应全部相同。
5. **先按“观测×格网 tile”提交不可变 Zarr，再通过 Parquet 组成时序。** 不给一天只留一个槽，不跨年扩容一个巨大可变数组，不将重采样结果称为原件无损归档。

离线实施阶段使用 SR8 合成档案联调，当时未新增订单且未找到历史 canary 原路径。随后按冻结的 DRC 小样本计划完成 2 个真实订单，接收 3 景 SR8＋UDM2，日期为 2020-09-17 和 2020-11-23（后者同日两景），累计接收 2,757,487,206 B，低于 3 GiB。现已建成 4 个 UTM tile 上的 12 个独立 Zarr 切片，并通过完整格网的独立 GDAL 参考比较和幂等重放；详细冻结身份与范围见 11.2。全球扩展、完整 CF/GeoZarr 符合性、跨期配准、分类/统计面积精度及性能验收分别保留门槛，不能由读写一致性替代。

### 1.1 本次采纳的执行约束

| 约束 | 执行决定 | 当前状态 |
| --- | --- | --- |
| 原件可追溯 | 保留已有 TIFF/UDM/XML/JSON；UTM 与 Quad 各自从原件派生一次，禁止把 UTM 结果再次 warp 成 Quad 作为默认流程 | 原件保留与独立派生已实现；新增处理仍须遵守 |
| 主库用途 | 区域 UTM 3 m 为主；真实 Quad 标为 comparison，自定义 geobox 标为 experimental，不能因同一 Quad ID 自动混库 | schema 2 已冻结用途并验证来源；旧计划沿用旧合同 |
| 格网适用范围 | 冻结投影带、南北半球、适用域和唯一归属；越界不能静默使用邻带投影 | 已校验完整 AOI 的区域 UTM 范围；全球分带路由仍未实现 |
| 空间尺度 | 保留 2048² 核心、3 m、6144 m 步长；chunk 512² 是初始布局参数 | 已实现；不原位改动已发布格网 |
| 邻域 | 默认持久化 halo=0；有分类/滤波需求时先从相邻 tile 拼接上下文 | 已实现同观测 UTM 邻域读取，返回核心窗口与缺邻居状态 |
| 统计归属 | 数据有效、晴空、核心归属、分区归属分别判断；重叠和缺测不能重复计数或冒充有效面积 | 逐波段/质量掩膜与地块面积函数已实现；全局跨带归属与统计误差校正仍未实现 |
| 科学验收 | 存储一致性、跨期配准、分类精度、面积误差分别出具证据 | 已通过离线测试及 DRC 真实 SR8 存储/采样/重放验收；跨期配准、分类与统计面积精度仍待验收 |

不为模仿 GF 另建一份原生 Zarr，也不提前引入持久化重叠瓦片、自动精配准、全球路由或新框架。已有 TIFF 已承担原生保存职责；这些扩展分别以实际读取瓶颈、算法需求或区域扩展为触发条件。

## 2. 半年、年度 Basemap：已排除什么，尚不能确定什么

### 2.1 本账户的查询证据

两次查询均未传 AOI、bbox、日期或本地 cadence 筛选。第一次完整查询 `/basemaps/v1/series/` 与 `/basemaps/v1/mosaics/`；后一次改用每页 100 条并逐系列核对。后一次时间为 `2026-09-26T05:27:12.466541+00:00`。

| 核查 | 返回结果 | 能说明什么 |
| --- | --- | --- |
| Series 总表 | 3 个系列 | 当前凭据可见系列范围 |
| 全 Mosaic，原分页 | 50＋50＋50＋50＋50＋36，末页无 next | 286 个唯一 Mosaic，没有在第一页停止 |
| 全 Mosaic，100 条分页 | 100＋100＋86，末页无 next | ID 集合与原查询完全相同 |
| Global Monthly | 128 个 | 从对应 series 的 mosaics 端点独立查询 |
| Global Quarterly | 42 个 | 同上 |
| PS Monthly Sen2_normalized_analytic Partner Plan | 116 个 | 同上 |
| 三个系列的并集 | 286 个，恰等于全 Mosaic 集合 | 未发现系列目录与总目录不一致或漏掉独立 Mosaic |
| 原始 interval | `1 mon`：244；`3 mons`：42 | 此目录没有半年、年度或未知周期候选 |
| 名称及实际 acquisition range 复核 | 月产品 28–31 天，季产品 90–92 天；无超过 100 天候选 | 不是只依赖一个本地周期解析分支 |
| 官方历史半年产品名称精确查询 | `planet_medres_normalized_analytic_2015-12_2016-05_mosaic` 返回 0 | 该已知历史产品当前未向本 Key 返回 |

因此，**没有证据指向 W16 位置筛选、客户端漏页或本地把半年误归类导致的漏检**。但 API 返回的仍是经过账户授权的目录，不能据此排除账户区域/时间授权、订阅产品配置、历史产品下架/迁移或服务端目录行为。当前结果也不是一次明确的“半年产品下载被 403 拒绝”，不能直接断言是哪一种权限缺失。

官方 API 将这些列表定义为当前用户可访问的资源；精确的授权范围须以实际账户和产品为准。[Basemaps API](https://docs.planet.com/develop/apis/basemaps/)、[API schema](https://docs.planet.com/redocusaurus/basemaps-api-spec.yaml)

本地无凭据证据在 `.tmp/basemap_multicadence_20260926/catalog_crosscheck.json`；可随仓库审阅的摘要见 [多周期下载与目录复核回执](evidence/basemap_multicadence_smoke_20260926.md)。

### 2.2 产品术语和进一步验证办法

历史 NICFI 说明列有覆盖 2015-12 至 2020-08 的半年产品阶段，及 `PS Tropical Normalized Analytic Biannual` 等系列。它证明半年产品实际存在过，不证明当前所有账户都能下载。阶段末尾可能有非整六个月的过渡产品，仍须逐个读取实际时间字段。[NICFI User Guide](https://assets.planet.com/docs/NICFI_User_Guide_EN.pdf)

历史资料中的 Global Basemap “每年更新”，与当前官方 Global Mosaic 的 Q3 季度描述，不能自动解释为全年十二个月参与合成。必须分别记录 `publication_cadence`、供应商名义合成区间、原始 `first_acquired/last_acquired`；缺乏依据的字段保持 null。[历史 Basemaps 介绍](https://learn.planet.com/rs/997-CHH-265/images/Planet%20Basemaps%20One-pager_Letter_Online.pdf)、[当前 Mosaics 说明](https://docs.planet.com/data/imagery/mosaics/)

后续如果在 Planet 账户界面或合同中看到半年/年度产品，验证路径是：取得实际 series/Mosaic ID → 用同一 Key 直接查询 ID → 记录目录可见性、时间字段及 `quad_download` → 检查目标 AOI 的 Quad → 冻结预算并下载一个真实 Quad。不能用客户端选择六个月/十二个月的时间窗口替代这一步，也不能自动购买权限。现在已完成的是月度、季度的真实下载；半年、年度仍没有真实下载验收证据。

## 3. 当前存储与代码审查

### 3.1 先纠正存储表述

| 路径 | 当前真实存储 | 本方案的关系 |
| --- | --- | --- |
| 旧月度 Basemap B0 | Zarr＋SQLite/JSON，年度 12 月槽 | 保持既有格式 |
| 新通用 `basemap-*` | 独立原生 Zarr＋SQLite＋Parquet，JSON 清单 | 已支持多周期身份和隔离；可复用提交思想 |
| 当前 `scene-*` | 原始 TIFF/UDM2/XML/JSON＋SQLite＋七表 Parquet 快照 | 保留为不可替代的来源证据 |
| 已新增 `scene-cube-*` | 派生 Zarr＋独立 SQLite 运行账本＋Parquet slice 快照；格网在冻结计划/切片 JSON 中 | 持久化与读取已实现；DRC 真实 SR8 的 12 个切片通过存储/采样一致性核验 |

Zarr 保存像元，Parquet 负责分析索引，SQLite 负责事务和恢复，JSON 保存小型清单。称为“Zarr＋Parquet”不意味着应删除事务账本。

### 3.2 实施前审查记录

下表描述本轮修改前的行为，作为问题依据保留；修复后的现状见 3.3，不能将本表读成当前代码行为。

| 代码 | 已有能力 | 本次发现、实施前必须处理的缺口 |
| --- | --- | --- |
| `scene_reader.resolve_scene_assets()` | 按来源快照、计划、地块、profile 解析资产 | 派生计划仍须冻结具体 observation ID 和源 SHA，不能仅保存未来可变化的 active 指针；时间须规范化 UTC 后排序 |
| `scene_reader.read_scene_window()` | 读取原生 TIFF 的矩形窗口 | 未返回逐波段有效 mask，也未返回精确多边形 mask；资产行 verified 不等于本次实际文件 SHA 已复核 |
| `scene_reader.read_scene_timeseries()` | `WarpedVRT` 双线性重采样后 `np.stack` | 全景时序留在内存；无同步 UDM2/有效性；目标格网检查有限；未显式限定输出 dtype、nodata、单位；整数双线性可能舍入；空结果默认 float64 |
| `scene_quality.audit_observation()` | 地块局部质量统计 | 从 assets 行取 nodata，但索引 nodata 位于 bands；未使用真实 raster masks；分母来自已与来源裁切的窗口，会高估部分覆盖地块的覆盖率 |
| 同上 UDM2 部分 | 提取分类占比 | 只核对窗口形状；用全部波段“任何非零”判断已分类，混入 confidence/位字段语义；应校验完整格网和版本 |
| `scene_archive` 来源提交 | 文件 SHA、角色、profile、原件版本归档 | 来源 image/UDM 已有同格网校验；派生后仍须共同目标格网。归档头信息尚不足以代替完整 TIFF scale/offset/mask/tags 复核 |
| `scene_index.publish_snapshot()` | 写七表和快照指针 | 多次 SELECT 未显式固定同一只读事务；独占创建的 `.publisher.lock` 在强制退出后可能遗留；先修复，再作为派生来源基线 |
| `scene_index.current_snapshot()` / `scene_verify` | 定位快照、检查来源文件 | 不应仅检查 manifest 存在；须验表哈希、关系、路径和固定 generation，派生 verifier 另验 chunk 完整性 |

### 3.3 当前实施状态

| 范围 | 当前代码 |
| --- | --- |
| 读取/质量基线 | 已修复 UTC、目标格网、实际 mask、完整 AOI 分母和 UDM 合法性；`iter_scene_grid_windows()` 提供有界 nearest 影像/UDM/掩膜对齐；原件时序读取限制结果预算 |
| 原件快照 | 七表发布改为一致读事务和进程退出可释放的 OS 锁；读取验证 manifest、表 SHA/schema/行数、关系和路径 |
| 固定派生计划 | 冻结源 generation/hash、具体 observation/角色 SHA、实际 header、软件、AOI、目标格网及预算；源路径迁移不进入内容身份 |
| 持久化/查询 | 每观测×tile 独立 Zarr，读回核验、重跑恢复、SQLite 提交与 Parquet；`CubeReader` 支持产品/格网/时间筛选和批量点/窗口读取 |
| 本次增量 | schema 2 格网准入；`scene-fetch --cube-output` 双阶段恢复；同观测 UTM 邻域；分数覆盖/椭球面积函数；合成 SR8 的 Xarray 回读 |
| 真实 SR8 验收 | DRC 3 景、2 个日期、12 个切片；全格网独立 GDAL 参考覆盖 768 个窗口、50,331,648 个空间像元，8 波段及 mask/UDM/QA 检查通过；重放不增加订单/接收量，不改已有派生文件 |
| 尚待验收 | SR4/Visual、完整 CF/GeoZarr 符合性、跨期配准、全规模性能合同、分类/统计面积精度；不自动跨区/日期线拼接，不产生时间合成 |

源码见 [scene_reader.py](../src/psgrits/scene_reader.py)、[scene_quality.py](../src/psgrits/scene_quality.py)、[scene_index.py](../src/psgrits/scene_index.py) 与 [运行指南](scenes_cube_usage.md)。SR8/SR4/Visual 已有处理参数和产品隔离，合成档案联调及本次真实派生验收均以 SR8 为范围；不能据此替代其他 profile 的独立验收。

## 4. 全球空间分辨率与 Quad 的选择

### 4.1 必须区分的四件事

1. **原始成像 GSD**：随卫星代际和轨道等变化，不能认为所有 Scene 都原生 3 m。Planet 2026 规格列示 PS2/PS2.SD 约 3.0–4.1 m，PSB.SD 约 3.7–4.2 m。
2. **交付像元间距**：Ortho Scene 通常交付为 WGS84/UTM、3 m 像元。这是正射采样间距；统一为 3 m 不会创造原始影像没有的细节。
3. **像元位置**：两个 TIFF 即使都标 3 m，CRS、原点或像元相位不同，也不逐像元对齐；必须核对完整 affine。
4. **定量可比性**：落在相同格网仍可能存在残余定位偏差、观测角度、光谱响应和辐射差异。重投影不等于配准或辐射协调。

以上交付规格和 GSD 见 [Planet Combined Imagery Product Specifications，2026-06，PlanetScope 章节](https://assets.planet.com/docs/Planet_Combined_Imagery_Product_Specs_letter_screen.pdf)。Scene 是独立重叠影像，并非预定义全球瓦片集。[PlanetScope 官方说明](https://docs.planet.com/data/imagery/planetscope/)

Planet 自身的 ARPS 也是固定格网时序的可行例子，包含额外的几何、辐射处理；官方规格描述了 3 m UTM 格网。本仓库将 PSScene 重投影为 Zarr，不能因此称为 ARPS，也不能推断当前 pipeline 已能下载该产品。[ARPS 规格](https://docs.planet.com/data/imagery/arps/techspec/v1-1-0/)

### 4.2 三种合理格网

| 方案 | 建议用途 | 代价与边界 | 优先级 |
| --- | --- | --- | --- |
| 固定区域 UTM 3 m | 地块定量分析、长期时序，保留 Scene 的交付采样尺度 | 跨 UTM 区需要分区或明确选定区域 CRS；全球不是单个数组 | 首期主库 |
| 指定 Basemap Quad 原生格网 | 与该 Basemap 做逐像元空间对照 | Scene 会重采样到 Quad 像元；Web Mercator 地面尺度随纬度改变，不直接用投影面积计地类面积 | 显式选择的独立对照产品 |
| 区域等积等其他项目格网 | 大区域面积统计、特定研究项目 | 需单独冻结 CRS、畸变范围、像元面积和重采样规则 | 有实际需求再加 |

经纬度固定度数格网不适合作为“全球统一 3 米”的实现。UTM 的标准适用范围也不覆盖极区；执行合同要求拒绝超出所选适用域的请求，全球扩展时另定义极区格网，不能静默套用最近一个 UTM 区。新计划已检查完整 AOI 的经度带、南北半球和纬度范围；Norway/Svalbard 例外路由区域在规则未实现前明确拒绝，不能宣称已支持全球分带。[PROJ UTM](https://proj.org/en/stable/operations/projections/utm.html)

常规 UTM 范围为 80°S 至 84°N；极区属于另一个明确的格网配置范围。[USGS UTM/UPS 定义](https://geology.usgs.gov/tools/metadata/standard/04.html)

### 4.3 Quad 能沿用，但有两个层次

**仅沿用空间索引**：保存 `scene ↔ quad`、`UTM tile ↔ quad` 的相交关系，作为检索入口；像元仍在 UTM 3 m 格网。这样没有逐像元对齐承诺，也不能把 Quad ID 当作完整 grid ID。

**沿用完整像元格网**：从一个已验证 Basemap representation 复制真实 CRS、affine、width、height，冻结为目标格网，将 Scene 和 UDM2 分别重投影至此。只要采用完全相同的像元边界，两者可以空间对齐；来源产品、波段、时间和辐射语义仍分开。

典型 L15 Basemap Quad 为 EPSG:3857、4096×4096、约 4.77 m 投影像元。地面线性尺度近似为 `4.77 × cos(纬度)` m：赤道约 4.77，30°约 4.13，45°约 3.37，60°约 2.39；这是 Web Mercator 的近似解释，不是成像能力随纬度提高。其他产品应以真实 TIFF 为准。[Mosaics 格网说明](https://docs.planet.com/data/imagery/mosaics/)

不能同时要求“保持同一 Quad 边界、4096 像元、3 m 像元、与该 Basemap 严格对齐”。改变其中一个条件就形成新格网。即使沿用 Quad 名称，也须以完整格网哈希隔离不同分辨率、原点和尺寸；更细的重采样不会增加真实信息。

### 4.4 GF-GRiTS 的可复用策略与边界

审查对象固定为上述提交的现行 N01/A03 路径，不能把旧的 4096 m 草案或独立的 6°/100 km 格网工具当成当前 H040 实现。

| GF-GRiTS 的现行做法 | PS-GRiTS 的采纳方式 |
| --- | --- |
| N01 保留源 CRS、affine、shape、dtype 和 DN；A03 是显式重采样产品 | 原始 TIFF 层与派生 cube 分开；无损压缩不等于空间重采样无损 |
| CGCS2000 3°高斯–克吕格，按真实足迹分带 | 借鉴低变形分带与固定归属；全球 PS 主库保留 WGS84/UTM，中国协同分析有需求时再登记 CGCS2000 配置 |
| 核心 4000 m、每侧 halo 40 m、存储边长 4080 m | 借鉴核心/上下文分离；4000/3、40/3 均非整数，不能照搬到 PS 3 m |
| 固定空间核心边界，不同分辨率独立 profile/store | PS 的产品、完整格网和处理策略分别冻结；不统一上采样成 1 m |
| coverage、source validity、zone、ownership 分层 | 保留 PS 逐波段有效性和 UDM 语义，按需补归属；不能用 GF 的二维有效性 mask 替换 PS 波段级信息 |

GF 当前 H040 注册 0.8、1、2、2.5 m，未登记 0.5 m 分析 profile。其 4000 m 是投影坐标长度，并不保证不同投影带内严格相同的椭球面积。Halo 提供邻域信息，不校正原始定位偏差；相邻投影带的输出也不能承诺逐像元相同。

来源：[设计原则](https://github.com/ottoKae/GF-GRiTS/blob/664a672aa296bad8c8820fa27030fba9f11a148e/docs/grid-design-principles.zh-CN.md)、[H040 实现](https://github.com/ottoKae/GF-GRiTS/blob/664a672aa296bad8c8820fa27030fba9f11a148e/src/gfgrits/overlap_grid.py)、[原生保存实现](https://github.com/ottoKae/GF-GRiTS/blob/664a672aa296bad8c8820fa27030fba9f11a148e/src/gfgrits/zarr_io.py)。3857 的适用性与测量限制另见 [PROJ](https://proj.org/en/stable/operations/projections/webmerc.html) 和 [IOGP Guidance Note 23](https://www.iogp.org/bookstore/wp-content/uploads/sites/2/woocommerce_uploads/2017/01/373-23.pdf)。

## 5. 格网注册表与空间切片

### 5.1 首期推荐参数

- 主库：固定区域 UTM，`resolution=3 m`，north-up，像元解释为面积，坐标处理强制 x/y 顺序。
- tile 核心：2048×2048，投影宽高/步长 6144 m；默认持久化 halo=0。Zarr 空间 chunk 初值 512×512。调整 tile/原点生成新格网；仅改 chunk 不改变科学格网，但当前处理身份仍会改变，须创建新计划而非覆盖旧 store。
- 原点：区域投影坐标系中的 `(0,0)` 格网锚点。当前 W16 项目可从配置的 EPSG:32717 开始，但在计划中核对地块范围、来源 CRS 与投影适用性后才能冻结。
- AOI 只决定需要哪些 tile 和来源；tile 内保存该 Scene 与整个 tile 的交集。地块边界作为查询 mask，避免因不同 AOI 改变同一 slice 的像元内容。
- Quad 模式：读取选定 Basemap 的实际格网，不从名称猜 EPSG、zoom 或 4096；将 Basemap grid ID 和完整格网内容都写入注册表。

### 5.2 格网身份

当前新计划采用 schema 2，规范化 grid spec 包含 `grid_contract_version=2`、`purpose`、`applicability` 和 `ownership`，参与家族哈希（Basemap 来源引用不作为科学格网定义）；具体 grid 行保存其 spec。注册信息复用计划，不另建数据库。旧 schema 1 的家族身份与读取合同保持原样。跨基准、坐标历元及外部转换格网认证仍是按需扩展，不能仅凭 CRS 中的 datum 字段声称完成亚米级认证。

`grid_family_id` 的输入包括规范化 CRS 定义、轴序、datum/必要的 epoch、像元解释、分辨率、原点、tile 大小、格网版本和区域所有权规则。保存原始 WKT 与规范化定义，不用不稳定的显示字符串作为唯一依据。

`target_grid_id` 表示某一具体 tile 的完整 CRS＋六项 affine＋width＋height；`tile_id` 是格网家族内的空间地址。现有来源 `grid_id` 保留其原义，不改成新目标格网 ID。

稳定像元地址采用 `(grid_family_id,target_grid_id,row,col)`，可反算像元边界和中心，再映射到 chunk。Quad/H3 等地理索引不替代这个地址；H3 本身也非严格等面积格网。

以 `L=2048×3=6144` 为例：

```text
tile_x = floor(easting / L)
tile_y = ceil(northing / L) - 1
left   = tile_x * L
top    = (tile_y + 1) * L
affine = [3, 0, left, 0, -3, top]       # a,b,c,d,e,f；像元左上角
center(col,row) = (left+3*(col+0.5), top-3*(row+0.5))
```

上述公式用于点的唯一归属：x 为 `[left,right)`，y 为 `(bottom,top]`，与 north-up 栅格的 `row=floor((top-y)/3)` 一致；点恰好在顶部格线时归 row=0，不落入 row=height。负坐标按数学 floor/ceil，不能向零截断。多边形选 tile 以正面积相交为准，只有共享边线时不增加一份面积；点查询另测试精确格线和原点。检查有限数值、正整数尺寸、可逆 affine、允许的旋转和目标 CRS。首期注册的目标格网仅允许 north-up；来源旋转格网可经验证的 warp 读取。

不可为每景、每个 chunk 单独计算“最合适的”目标 transform。GDAL 的 `-tap` 仅对齐到分辨率整数倍，不能代替这里冻结的完整格网。[GDAL warp 文档](https://gdal.org/en/stable/programs/gdalwarp.html)

### 5.3 全球扩展规则

统一索引可以包含多个 UTM zone/南北半球格网家族。全球模式须固定 zone 归属多边形、边界例外和极区处理，跨日期变更线先拆几何。不能逐景按中心点自动更换某个地块的目标 CRS。

跨区 Scene 可以进入多个目标区 tile。为避免统计双计，明确每个分区的 owned-area mask；为插值保留的边缘重叠像元不自动计入面积。跨区查询返回分区集合；需要一个连续数组时，另给明确目标格网重采样。首期仅支持配置好的研究区域，全球分区的性能和边界测试通过后再开放批量模式。

### 5.4 核心归属与按需邻域

一个 UTM 家族内沿用 5.2 的固定核心边界，不增加重复存储。`CubeReader.read_neighborhood()` 已在同一产品、格网家族、源观测及修订下，按 `halo_pixels=h` 读取相邻 tile 拼成 `(W+2h,H+2h)`，返回核心窗口及邻居状态；只把核心 `(W,H)` 作为默认输出与统计范围。例：`h=16` 对应每侧 48 m；这只是尺寸示例，实际半径由模型感受野或滤波核确定。

缺失邻居、未覆盖和质量未知分别返回状态，不能填 0 后视为真实观测，也不能暗中借用另一日期补边。质量未知在 `clear-only` 下无效，`observed` 仍按影像的逐波段有效性读取。若任务要求完整邻域，E3a 规划应包含必要的相邻核心 tile，并使用已有已验证原件补建；reader 本身不隐式下载或建库。跨投影带的邻居不由这个函数隐式 warp，须另选明确分析格网。一个目标 chunk 在 warp 时需要的**来源采样边缘**，与下游窗口需要的**目标邻域**是两种机制，不能相互替代。

同一投影家族的核心归属可由格网坐标计算，无需为每景重复存满幅恒定 mask；跨带 `owned_area` 使用固定、版本化几何，面积计算在边界做精确相交。像元中心归属只适合离散寻址，不能替代面积分割。分类训练按空间块/地块/日期划分，包含同一地物的邻域不得跨训练与验证集泄漏。

只有邻域读取的实测 I/O 成为瓶颈，才考虑派生持久化 halo 视图；此时另给 layout/view 身份与核心窗口，旧核心库保留。引入其他分辨率时要求核心跨度与 halo 各自可被该分辨率整除；共享空间边界不等于可直接堆叠波段或像元。

### 5.5 E1 格网准入与计划预检

1. **用途与适用域：** 在计划中显式记录主分析/对照用途。首期主分析配置限定区域 UTM，核查完整 AOI 的经度范围、南北半球及 CRS 适用域；不能只看中心点或源 EPSG。将纬度带例外、日期线和跨带请求列为明确拒绝/拆分项，全球自动路由留到 E5。核心 tile 超出合法带域的部分可以保存上下文，但不得作为该分区的统计归属。
2. **显式格网与 Quad：** `kind=explicit` 是通用 geobox，不能因 JSON 含 `basemap_reference` 就认证为真实 Quad。专用 Basemap 来源参数执行 `verify_record` 并复制真实 header；E1 已将来源约束统一到规划入口，手填引用无法绕过。普通 explicit 标为自定义实验格网，不自动认证为主分析产品。
3. **源与目标关系：** 记录 CRS、像元基向量、相位偏移和采样尺度；仅 CRS 等价、基向量一致且整数像元偏移的重叠窗口可判为无需重采样。当前 writer 统一走 nearest warp，没有单独的直接复制优化分支。保留这一分类用于验收，性能实测需要时再加复制分支。
4. **变换可复现：** 冻结实际 CRS 定义、坐标变换操作与精度信息，使用到外部格网文件时记录版本/SHA；需要时记录 datum/epoch。未知精度明确标记，不能把 WGS84 与 CGCS2000 直接视为亚米级等价。首期区域 UTM 不引入新的基准转换任务。
5. **元数据与兼容：** 格网版本、用途、适用域和归属规则进入计划；影响像元/有效范围解释的字段进入产品及处理身份。归属由固定格网配置定义，不能随输入地块变化。新语义生成新身份，旧计划/快照只按旧合同读取，不能回填字段伪装成通过新验收。

预检已保存选择理由、合法分析范围、边界/内部采样点的投影比例因子、源/目标相位、重采样分类、格网/处理身份和估算预算。`prepare_grid_spec()` 与 `preflight_grid()` 为下载衔接和独立规划共用入口；Basemap 从来源归档核验，不能从手填 JSON 绕过。有限采样不构成整个区域的严格误差上界，也没有自动通过项目精度阈值。记录的 pyproj 操作是 AOI 预检操作，不能冒充 GDAL 源影像实际 warp 操作；后者当前固定软件版本与输入格网，跨基准转换认证仍未实施。

## 6. 来源、产品、观测和版本身份

### 6.1 冻结输入

派生 plan 必须引用一个可验证的原始 Parquet generation、manifest/表哈希、选中的具体 `observation_id`、image/quality/XML/item JSON 的 asset ID 与 SHA256、profile、原始处理身份和 acquisition 时间。计划不能在执行时重新从 `CURRENT.json` 查找“最新景”。

输入限于已配置、已正射的 Ortho 资产：SR8 的 `ortho_analytic_8b_sr`、SR4 的 `ortho_analytic_4b_sr`、Visual 的 `ortho_visual`。三种 profile 均已接入处理参数，当前离线联调以 SR8 为主，SR4/Visual 尚待独立验收。Basic 未正射资产不能仅凭普通 CRS warp 接入；RPC/DEM 正射属于另一条尚未实现的处理链。[PlanetScope 资产说明](https://docs.planet.com/data/imagery/planetscope/)

创建计划时验证来源关系、路径边界与文件头；构建前在受控只读来源条件下复验文件 SHA。若来源可被其他程序修改，构建期间检测变化并失败，不能继续用混合版本输出。记录软件版本和完整处理配置。绝对磁盘路径仅用于定位，不进入内容身份，以便迁移归档。

处理配置哈希必须包含 writer 算法/schema 版本及实际影响输出的 Rasterio/GDAL/PROJ 版本；变更数值、格网或 mask 语义时升级算法版本。影响坐标变换的外部格网文件如有使用，也要固定其版本/校验和。无关的运行时间、主机路径等仅记录，不进入像元身份。

### 6.2 身份分层

| 身份 | 内容与规则 |
| --- | --- |
| `source_observation_id` | 来源景及供应商处理修订；从冻结来源快照读取 |
| `cube_product_id` | profile、真实波段语义/顺序/单位、传感器/处理兼容策略、目标格网家族、输出 dtype/scale、重采样、QA/配准策略版本 |
| `slice_id` | 具体源角色 SHA 集合＋source observation＋目标 tile grid＋完整处理配置哈希；首期保守包含全部角色版本 |
| `derived_plan_id` | 冻结 slice 集合、源快照、地块关系、预算和选择策略；不同计划可引用同一个已提交 slice |
| `generation` | 当前一次索引发布；读者固定 generation 后不随新下载/修订变化 |

SR8、SR4、Visual 不混入同一波段 schema。源 dtype、辐射单位、scale/offset 或产品处理类型不兼容时分开；不能把 SR4 第四波段当 Alpha。当前只支持 nearest，UTM 与明确 Quad 格网分别形成产品；未来加入其他数值算法须生成新身份。当前按已知 instrument 分区，缺失值显式归入 unknown；这不代表已验证不同来源的辐射可比性，协调算法与更严格的兼容策略另行验收。

元数据修订也生成可追踪版本；首期允许保守地重新建 slice，后续如需复用相同像元，必须证明改变的元数据不影响解释，不能仅比较 image SHA 后覆盖其他来源。

slice manifest 固定首次构建时的来源快照。其他计划在 observation、角色 SHA 与处理身份相同且证据核验通过时可复用；新计划仍保存自己冻结的来源 snapshot 和 slice 引用，不改写旧 manifest/索引中的构建来源。按地块/窗口读取须指定 `derived_plan_id` 或显式 slice 集合；全归档扫描需明确选择，不能把其他计划的选景混入当前请求。

### 6.3 同日多景与时间语义

持久化维度叫 `observation`，另存带时区的 `acquired_utc` 和 `utc_date`。按解析后的 UTC 时间、稳定 scene key、修订 ID 排序；不同偏移的字符串不可直接排序。无时区时间拒绝，未知时间保留 null，不虚构午夜或 1970。

同一天 A、B 两景必须保留两个观测，即使覆盖相同地块。来源景的一次重新处理是 revision，不能自动当成独立第二次成像；来源快照/选择策略决定读哪个 revision。跨快照读到多个 revision 而无规则时报告歧义。

查询采用明确的 `[start,end)` UTC 区间；仅日期的 CLI 输入若采用包含结束日语义，先转成次日零点边界并记录。Basemap 的合成区间不能冒充 Scene 的瞬时时间。

对接外部 loader 时显式验证分组：例如 ODC-STAC 的 `time` 会融合相同时间戳项，`solar_day` 会按日分组；原始观测层需逐项保留。同一时间戳两景不丢失应成为适配器测试，不能依赖工具默认值。

## 7. 数值、重采样和质量掩膜

### 7.1 首期保守默认：最近邻＋原始 SR DN

首期 SR8/SR4 保留来源整数 dtype 和经验证的单位/scale，重采样采用 nearest；UDM2、位字段、分类 mask 也采用 nearest。这样每个有效输出值来自一个来源像元，便于核验，不会额外引入双线性整数舍入。它仍改变空间采样，不能宣称整个转换与原始 TIFF 无损等价。

仅当 CRS 等价、像元基向量一致、边界相位为整数像元偏移时允许重叠窗口直接复制；无需要求来源和目标整幅尺寸相同。容差只用于验证浮点数表示误差，量纲为像元，并冻结上限；半像元偏移必须 warp。

SR 反射率常用 DN/10000 表示，但不得仅凭 dtype 或波段数推断。核对 profile、官方规格及 XML/metadata；TIFF 未声明 scale 时保留“TIFF 原值”和“经产品规格确认的物理变换”两个证据。Visual 不得套用 SR 缩放。[Planet 影像规格](https://assets.planet.com/docs/Planet_Combined_Imagery_Product_Specs_letter_screen.pdf)

### 7.2 可选插值不能只换一个参数

后续 bilinear 产品显式输出 float32，并声明使用 DN 单位还是物理反射率，不能先在 uint16 中插值再假称保留了小数。若产品定义为晴空插值，必须在来源空间排除无效/污染样本，而非插值完成后仅套一个 nearest 云 mask。

建议对科学波段采用有效支持加权：`value = sum(w_i * valid_i * value_i) / sum(w_i * valid_i)`，另存/计算有效支持比例，冻结最小支持阈值及缺失值规则。质量优先要求整个光谱向量使用同一有效支持，防止不同波段取不同样本造成指数偏差。裸 nearest 对齐的 UDM2 仅表述最近来源位置，不能完整代表 bilinear 混合像元的质量；后者的 `analysis_valid` 必须由实际参与样本推导。

公式合同限定为非负权重：`support = sum(w_i * valid_i) / sum(w_i)`；分母包含完整理论核内景外样本的权重，景外按 invalid，不能重归一化后伪装成 100% 覆盖。有效权重为 0 时输出 invalid。无效 NaN 先按条件替换再求和，避免 `0 × NaN` 污染结果。cubic/lanczos 等可能含负权重的核不在此合同内；普通 `WarpedVRT(resampling=bilinear)` 本身不等于已经实现上述质量策略。

块边界应保留插值核需要的来源 halo，目标窗口由同一完整 transform 推导；不得独立插值每块再拼出接缝。average/downsampling 为单独策略，分类、位字段不得求均值。用手工可计算的含云边界样本证明正确后才开放这些模式。

### 7.3 掩膜分层

| 层 | 定义 | 缺失/无效的表达 |
| --- | --- | --- |
| `band_valid` | 来源该波段真实 raster mask、nodata、有限值和空间覆盖，按规则变换 | false；不能仅用 `value != 0` |
| `quality_known` | 有对应质量资产、目标位置在有效质量覆盖内、版本与分类可解释 | false；不等于晴空，也不等于有云 |
| UDM2 原始 8 波段 | nearest 后保留类别、confidence 和 unusable 位字段 | 零填充须配套 coverage/known，不能单独解释 |
| `analysis_valid` | 按已冻结 band set/质量策略计算，例如所有必需波段有效且已知晴空且满足 unusable 规则 | 可由读取接口计算；缓存时带策略哈希 |
| AOI mask | 当前地块几何和像元纳入规则 | 查询时应用，不写死到公共 tile 的影像中 |

UDM2.0 与 UDM2.1 均为 8 波段，但 haze 语义有变化；2.1 的 heavy haze band 保留为零。confidence 是 0–100 数值，第 8 波段为位字段，不能将所有非零波段一概当作已分类。使用产品/处理证据确定版本，不能单凭采集日期推断。[UDM 官方说明](https://docs.planet.com/data/imagery/udm/)

默认分析规则建议 `clear-only`，同时保存云、阴影、雪、薄雾等原始分类供重新分析。`unusable` 可先采用任意已定义异常位即排除的保守规则；若改为按波段解码，需明确传感器与 bit→band 映射并形成新策略。保留原始 DN，不把所有非晴空像元永久改成 0。

对 UDM2 的有效覆盖不能盲目把每个分类波段的 0 当 nodata：某像元在“cloud”波段为 0 通常仅表示不是云。结合资产 footprint、真实覆盖 mask、blackfill 位和版本规定的类别合法性建立 `quality_known`。未知版本保留原始质量值，但不宣称通过 clear-only 策略。SR8/SR4 现有归档要求 UDM2；Visual 可能没有，派生索引必须显式标记未知。

这里“SR 必须有 UDM2”是本仓库的准入策略，不是所有历史 Scene 的固有属性；官方说明全球 UDM2 从 2018 年 8 月起提供，此后仍可能有个别缺失。不能为了覆盖历史补造质量数据。[UDM 可用性](https://docs.planet.com/data/imagery/udm/)

### 7.4 部分覆盖和地块质量统计

先在目标格网构建完整 AOI mask，冻结中心点法或 all_touched；不能先与某景相交，再把相交部分当总地块。以像元计数时使用：

```text
requested_pixels = count(AOI)
coverage_fraction = count(AOI & required_band_valid) / requested_pixels
quality_coverage_fraction = count(AOI & required_band_valid & quality_known) / requested_pixels
clear_fraction_of_requested = count(AOI & analysis_valid) / requested_pixels
cloud_fraction_of_classified = count(AOI & classified & cloud) / count(AOI & classified)
```

分母为 0 返回 null 并给原因。分子/分母、有效波段集合和策略哈希随统计结果保存，不用同一个含糊 `cloud_fraction` 指代多种分母。小地块要检查边界像元敏感性；跨纬度面积统计应使用真实面积权重或适合的等积格网，不能把 EPSG:3857 的投影像元面积直接当地面面积。

上述像元计数用于快速质量统计，不等同于正式地类面积。面积模式令 `a_i=ground_area(pixel_i∩AOI∩owned_area)`，类别面积为 `sum(a_i×valid_i×class_indicator_i)`，同时报告 requested、valid 和 unknown 面积。UTM 3 m 的 9 m² 同样是投影面积，不能视为严格等积。可缓存格网级 cell_area，再用分数覆盖加权；严格精度要求对相交几何计算椭球面积并验证误差。地图面积、概率加权期望面积和基于独立概率样本的误差校正面积是不同结果，详见 [面积合同](scenes_grid_downstream_review.md#7-面积估算应支持三种不同结果)。

当前 `scene_area.area_weights()` 已在有界窗口内实现相交几何的加密椭球面积与分数覆盖；`summarize_class_areas()` 输出单次观测的互斥类别面积、valid/unknown/unclassified-valid 和数值闭合残差。AOI 须显式投影到格网 CRS；完整 UTM AOI 越域拒绝，不能借传入 owned_geometry 自动进行跨带汇总。默认加密间隔 1 m、最多 262144 个窗口像元；这是待实测优化的地块参考实现。调用方须保存快照、观测、QA、类别定义和所用 ownership 几何；目前未自动发布面积产品或统计置信区间。

### 7.5 格网对齐之外的质量控制

在稳定、晴空区域比较多期残余位移，给出配准质量标志、测量方法和阈值。首期只标记/筛选，不自动移动影像；若启用精配准，变换模型、参考景、误差和版本必须进入处理身份，输出新产品。跨代际的光谱响应差异同样不能靠统一列名解决；定量联合分析需要独立验证的辐射协调策略。

本节为待实施合同，当前尚无实测配准报告或自动质量标记。测量须区分绝对定位误差、跨日期相对位移，以及本次重采样引入的边界/数值变化；只与一幅未核验参考景一致，不能证明绝对位置正确。GF 的实测报告同样把 DN/掩膜抽检与几何验收分开，不能将其抽检结果移用为 PS 的精度证据。[GF 验证范围](https://github.com/ottoKae/GF-GRiTS/blob/664a672aa296bad8c8820fa27030fba9f11a148e/docs/correctness-bounded-io-results-20260908.zh-CN.md)

保存局部位移分布、参考景和异常窗口，不能只用全图平均证明地块边缘均已配准。分类/变化检测门槛按部署目标验收；nearest 是首期易审计基线，不承诺所有指数、分类或降分辨率任务都最优。粗分辨率的质量占比/保守标志须用明确聚合规则，不对 bitfield 取均值。

## 8. Zarr、Parquet 与运行账本

### 8.1 当前首期物理布局

```text
<existing-scene-root>/                       # 原始归档继续由 scene-* 管理
<scene-cube-root>/
  scene-cube.json                           # 独立派生格式标识
  scene-cube.sqlite                         # committed slices 与 memberships
  plans/<derived_plan_id>/plan.json         # 来源快照、完整格网、处理和预算
  cubes/<product_id前16位>/<grid_id前16位>/<完整slice_id>.zarr/
    metadata.json                          # 来源/header/处理与存储校验清单
  index/CURRENT.json
  index/snapshots/<generation>/slices.parquet
  index/snapshots/<generation>/manifest.json
  index/snapshots/<generation>/manifest.sha256
  .staging/<slice_id>.zarr/
```

根目录可放在原归档的 `derived/` 下，但必须具有独立格式标识，不能让原件清理逻辑接管。路径标签只供阅读，身份以完整哈希及清单为准；验证所有相对路径都在对应根目录内。

每个首期 store 包含一个来源观测在一个公共 tile 上的结果，`observation` 长度为 1。同一 profile、格网、处理产品的多时相通过 Parquet 组成逻辑时序，**不是直接对 cubes 父目录调用 `open_zarr()`**。这保留历史插入和修订能力，也减少中断时的修改范围。

当前根组直接保存 `image(observation,band,y,x)`、`band_valid`、`udm(observation,udm_band,y,x)`、`quality_known(observation,y,x)` 和 `clear`。影像采用 `(1,1,C,C)` chunks，使单波段仍可独立读块。配置中的每个 profile 要求统一 dtype；未引入混合 dtype 波段容器。

坐标保存 x/y 像元中心、单 store 的 observation 槽 0、波段索引和 UTC 微秒时间；完整 source observation ID 在记录与 `metadata.json` 中。缺失或无时区采集时间当前拒绝规划。源 header 的单位/scale/offset、资产 SHA、处理配置、UDM 解释和格网由计划及切片清单保存；原始大 XML/JSON 通过不可变来源引用获取。

当前写入 Zarr v3 `dimension_names`、坐标及 `spatial_ref`，影像和公开 reader 均为 raw DN；未实现自动反射率模式。源 scale/offset 保留为解释信息，不能把 TIFF 默认 scale=1 当作经过验证的 SR 尺度。QA 的合法零值靠独立 mask 解释，不统一添加 `_FillValue=0`。已用 Xarray 2026.7.0 对合成 SR8 验证原值及默认 CF 解码下的 DN、合法零值、mask、坐标和 UTC；另已对 DRC 真实 12 个 store 完成窗口回读。完整 CF/GeoZarr 符合性、其他 profile 和物理反射率解码尚未验收。

每波段空间 chunk 初值 512²；影像实际 chunk 为 `(1,1,512,512)`，质量标志为 `(1,512,512)`。科学数据使用无损压缩，不套用 B0 的 Visual JPEG。当前明确写出全填充值 chunks；“不存在这个观测”“覆盖外无数据”“真实有效零值”靠索引和 masks 区分。缺少已声明 chunk 会报错，不能只凭数组 shape 接受 Zarr 默认 fill。

普通 reader 同样必须执行请求范围内的完整性检查：核对 manifest 哈希，按其声明判断相交 chunks 应存在还是明确省略，再校验完整相交 chunk 的像元/mask 哈希后裁出请求窗口。未声明省略的块缺失立即报错；不需要每次扫描未读取的全部时相。首期按完整 chunk 校验，避免部分窗口的值无法与整块哈希比较。

### 8.2 最小 Parquet 索引

先新增一个不可变 `slices.parquet`，一行对应一个已提交 slice，避免复制原有七表数据库。地块/窗口与 slice 的关系由冻结计划保存，源关系仍引用原快照；关系体量确实成为瓶颈时再加专门关系表。

完整解释信息分布在 Parquet、冻结计划和切片 `metadata.json` 中；当前并未把下表所有字段冗余到 Parquet。

| 字段组 | 当前保存位置与内容 |
| --- | --- |
| 来源 | Parquet 保存 archive/observation/scene ID 与 image SHA；计划冻结 snapshot/hash；切片清单保存各角色资产与 SHA |
| 产品 | Parquet 保存 profile/product ID；实际 band schema、仪器、dtype/单位/scale、质量解释在计划及切片清单 |
| 空间 | Parquet 保存 grid family/target grid/tile ID；完整 CRS/affine/shape 与可选 Basemap 引用在计划，目标格网另存切片清单 |
| 时间 | Parquet 为 `timestamp[us, UTC]` acquired；来源修订以 observation ID 区分，当前不接受未知采集时间 |
| 处理 | 计划/切片清单保存 nearest、质量解释、软件版本；其内容进入产品/切片身份，尚无精配准算法 |
| 存储 | Parquet 保存 slice ID、相对 Zarr 路径及 metadata SHA；切片清单保存数组、文件和解码窗口哈希 |
| 关系与状态 | 索引只含已提交项，保存源计划/地块及配对关系键；完整窗口成员关系在计划与 SQLite；质量值在独立数组 |

快照 manifest 记录表 SHA、行数、schema 版本及引用的配置清单哈希。读者先固定 generation，再校验 manifest/表；旧 generation 继续指向旧的完整 stores。全量 snapshot 内必须检查 slice 唯一性、引用存在及 key 一致。

读取会话首次验证 generation，在受控不可变/只读条件下缓存该验证；刷新/迁移/检测异常时复验，不能每次点查询都重新扫描整张表求 SHA。用 Arrow Dataset 的列裁剪与类型化 filter 筛选产品、格网、tile、时间和计划，再开相应 Zarr；请求的 chunk 校验仍保留。索引大到需要分区时再按粗粒度组织，避免每 tile 一个微小 Parquet 文件。

### 8.3 分块读取与写入

一次处理一个 observation/tile：打开来源 → 创建固定目标格网 VRT 或 warp 上下文 → 逐目标 chunk 读取影像与质量 → 计算有效性 → 写 Zarr → 读回校验 → 写不可变 manifest。复用目标格网上下文，不每个块重新选择投影。

已新增 `iter_scene_grid_windows(...)`，返回窗口、各波段值、有效性和质量；writer 消费此迭代器，来源由冻结计划绑定。原件 `read_scene_timeseries()` 已改为有结果预算的包装；writer 不使用全时序 `np.stack` 建库。

SR8 的一个 2048² tile 仅科学影像就有 64 MiB 未压缩数据；8 个 uint8 mask 和 8 个 UDM2 波段各约 32 MiB，还未计额外质量标志。一个 512² chunk 的这些基础数组约 8 MiB，但 GDAL 缓存、warp、压缩和读回缓冲会另占内存，不能把 8 MiB 当峰值。

首期一个 worker、受限 GDAL cache、受限线程，设可配置的构建内存/磁盘预算并实测。失败前保留已提交 slices。大量 tile×景会产生较多小文件；先记录文件数与读取耗时，达到真实瓶颈后再采用经过验证的 sharding/合并分段，不预先增加 Dask 或对象存储服务。

### 8.4 入库布局与查询布局分开验收

单 observation×tile 是可靠提交粒度，不保证长点时序读取最快。按每波段 `(1,512,512)` 完整冷解码，128 景/8 个 uint16 波段的一个点可需解码 512 MiB 科学数组却仅返回 2 KiB；这是成本计算，非实测耗时。首先实现按 chunk 合批的点/窗口查询；固定样地点可导出版本化特征 Parquet，任意点热点可按实测需求生成时间重分块视图。

可选视图冻结 ordered slice IDs 与 observation slot 映射，纯重排保持像元、mask、单位不变，用独立 layout/view ID；新历史观测/修订发布新视图。空间 chunk 32/64/128 和 8–32 观测时间段是待测候选，不是默认承诺。shard 控制对象数量，Dask 控制计算块，两者都不能替代合适的读取 chunk。详见 [查询层设计与成本](scenes_grid_downstream_review.md#4-像元快速读取原分块需要任务化设计)。

## 9. 提交、幂等与崩溃恢复

### 9.1 提交流程

1. 获取派生归档的进程级 OS 锁；首期串行写者。复用可在进程退出时释放的锁模式，不能仅靠“锁文件存在”阻止恢复。
2. 冻结计划记录待处理切片，SQLite 保存已提交 slices/memberships；当前不另建 planned/writing attempt 状态表。已提交 slice 验证身份和清单后复用。
3. 在同卷 `.staging/<slice_id>.zarr` 写所有 chunks、属性和清单。当前包括全填充值块也实际写出，清单列出文件哈希、逻辑窗口和解码校验和。
4. 读回每个预期窗口及 mask，验证 dtype、格网、值/校验和、来源和必需数组；完整验证通过后才允许发布。
5. 将完整 staging store 重命名到最终不可变路径；如果目标已存在，完整验证后复用，冲突则失败，绝不覆盖。
6. 在 SQLite 事务中记录 committed；只有 committed 才能进入索引。
7. 用同一显式 SQLite 读取事务导出 `index/snapshots/<generation>`；校验表/manifest 后原子替换 `index/CURRENT.json`。指针替换失败时旧 generation 仍可用，新 generation 可以重新发布。

目录、SQLite、Parquet 无法组成一个跨介质原子事务；上述顺序以不可变数据、有限状态和恢复核对保证读者不见半成品，不声称绝对断电原子性。涉及断电的保证取决于文件系统和 flush，必须通过恢复校验确认。

### 9.2 恢复矩阵

| 中断位置 | 恢复动作 |
| --- | --- |
| staging 未完整验证 | 该 slice 重新构建；命令报告错误，已提交 slices 不重做 |
| staging 已完整验证、未 rename | 当前同样重建该未提交 tile；首期不恢复 staging 内进度 |
| 已 rename、账本未 committed | 按最终路径扫描本计划 slice，验证完整性后补登记；不重复 warp |
| 已 committed、索引未发布 | 从一致账本重新生成索引并更新指针 |
| 发布新 generation 时崩溃 | 校验指针与候选 generation；沿用有效旧指针或完成发布 |
| 已发布 store 损坏或 chunk 丢失 | reader/verifier 报错并阻断该 slice；首期在新的派生输出根重建、发布新快照；旧受损快照继续明确失败，不原地覆盖 |
| 两个进程重复建同 slice | 首期全局锁＋唯一键；第二个进程复用已提交结果 |

首期恢复粒度是“一个观测×tile”，不承诺未完成 tile 内逐 chunk 断点续写。已经完成的 tile 全部复用；若实测单 tile 重建过慢，再增加经过校验的 chunk 检查点。自动清理只处理经解析确认位于本归档 `.staging` 的已失效 attempt；未知文件、来源原件及被旧快照引用的 store 不自动删除。

损坏修复与正常中断恢复分开：相同输入会得到相同 slice ID，首期不另引入同归档 materialization revision 体系来绕过路径冲突。需要归档内修复版本时再设计显式身份和引用迁移，不能临时删除旧路径后伪装成未发生损坏。

## 10. 接口与最小代码改造

### 10.1 已实现 CLI 与 Python 接口

```text
scene-cube-plan    固定源快照、profile、格网、地块关系、处理策略与资源预算
scene-cube-build   按冻结计划分块构建；预览后显式 execute；限制计划前 N 个 slices
scene-cube-status  列出已提交切片、产品、格网和来源身份
scene-cube-index   从 committed 账本重新发布 Parquet 快照
scene-cube-verify  完整文件与解码窗口核验，CURRENT/索引/账本一致性检查
scene-cube-point   指定产品、格网和 UTC 时间范围读取单点时序
```

`scene-cube-build` 只消费本地 verified TIFF；来源缺失则报错，由现有下载计划补齐，不隐式发起 Orders。当前 `scene-cube-verify` 为完整文件及解码窗口核验，同时检查 CURRENT、Parquet 与账本一致性；普通 reader 检查元数据和请求 chunks。参数与可运行命令见 [运行指南](scenes_cube_usage.md)。

当前 Python 入口是 `scene_cube_reader.CubeReader`：`read_window()` 返回 `(observation,band,y,x)`，`read_points()` 返回 `(observation,band,point)`，均返回掩蔽 DN、质量、来源及固定快照。必须明确 `cube_product_id`、`target_grid_id`、带时区 `[start,end)`；同景多修订需显式 `observation_ids`。结果预算使用 `max_bytes`，读取会话还限制匹配记录数；暂无另一个公开 `iter_scene_cube_windows()` 或 `read_scene_cube_timeseries()` 函数。

当前批量点按空间 chunk 合并请求，查询后逐切片打开和读取；邻域接口已提供 halo、核心窗口和缺邻居状态，具体示例见运行指南。分类适配器仍需按模型定义时间差及输入合同，模型的 bands/单位/scale/QA/时间规则/标签与模型版本必须固定。按地块/空间块/时间的验证策略对应部署目标，同一监督观测及其重复/修订不得作为独立样本泄漏到测试集。

### 10.2 复用与新增边界

| 模块 | 任务 |
| --- | --- |
| `scene_reader.py` | 严格 target-grid/UTC 检查；共享分块读取；真实 masks；保留现有调用兼容性 |
| `scene_quality.py` | 修正 nodata、覆盖分母、格网核对和 UDM 版本；共享质量解释逻辑，避免新旧统计各自一套规则 |
| `scene_index.py` | 显式一致性事务、可恢复锁、manifest/表校验 |
| `scene_cube_plan.py` | 已实现冻结来源、固定格网、产品/切片身份和预算校验 |
| `scene_cube.py` | 已实现分块派生、提交恢复、最小账本、slice 索引及完整核验 |
| `scene_cube_reader.py` | 已实现固定快照、Arrow 筛选、受预算点/窗口读取 |
| `scene_fetch_cube.py` | 共用下载/建库入口，冻结本批观测，TIFF 与 cube 独立提交，失败恢复后再进入下一批 |
| `scene_area.py` | 已投影 AOI 的有界分数覆盖与椭球地图面积；有效性、未知和互斥类别分别汇总 |
| `cube.py` / `basemap_archive.py` | 复用锁、完整 TIFF header、哈希、staging/不可变提交模式；仅抽取确实共用的小函数 |
| `cli.py` | 增加上列命令及预算参数，不改 scene-fetch 的原件语义 |

现有 `cube._fill_raster` 带固定 `time,y,x` 维度名等 Basemap 假设，不能未经调整宣称可直接写 `observation` schema。B0 的月槽/JPEG，以及 Basemap 的 series/Mosaic/Quad 身份不能复制给 Scene。首期无需新增第三方依赖，先检查现有可选安装组能否同时满足 Scenes 与 Zarr 使用。

当前 `scenes` 安装组本身不包含 Zarr；开发/验收可使用已有 `.[quad,scenes]` 组合，不要假设只装 `.[scenes]` 就具备 writer 依赖。将来若单列轻量 cube 安装组，再仅列实际使用的依赖。

## 11. 阶段、测试与验收门槛

### 11.1 已完成基线与下一轮顺序

原 P0 修复及最小 P1 持久化/读取继续复用；已完成 E1、下载衔接、E3a/E3b 的离线实现，以及 E4 中合成样本的 Xarray 回读。随后使用新下载的 DRC 三景完成 **E2 的存储/采样一致性与重放部分**；E2 的跨期几何配准部分仍待验收，不能将两个日期已入库等同于配准通过。分别见 [离线回执](evidence/scenes_grid_workflow_execution_20260926.md)、[DRC 真实数据回执](evidence/scenes_drc_real_validation_20260926.md) 和历史 [P0/P1 回执](evidence/scenes_cube_execution_20260926.md)。

| 顺序 | 工作与最小交付 | 主要修改位置 | 完成门槛 |
| --- | --- | --- | --- |
| E1：格网准入，优先执行 | 按 5.5 补用途/适用域/半球/经度带检查、版本化格网身份与预检摘要；保留核心 2048²、halo=0 | `scene_cube_plan.py`；`cli.py` 仅传递必要参数；相关计划测试 | 错带、错半球、越界、伪 Quad 引用均可被对应规则拒绝；显式 geobox 不能绕过用途准入；旧计划仍按旧合同读取 |
| E2：真实 SR8 小样本 | DRC 已下载 3 景、覆盖两个日期并保留同日两景；首景先 1→4 切片及重放，再完成主库 12 切片；存储与几何验收分别记录 | 现有 CLI、reader、verifier 与独立参考诊断；本次数据验收不修改运行时代码 | 存储/采样与重放部分已通过；仍须跨期稳定目标位移与边界变化报告，不能用两日期已入库替代几何验收；扩样另冻结计划和预算 |
| E3a：有邻域任务时 | 同观测跨 tile 窗口拼接，返回核心窗口、有效性和来源；不持久化 halo | `scene_cube_reader.py` 及最小边界测试 | 拼接与同格网大窗口参考一致；缺邻居不冒充观测；核心统计无重复；跨带显式失败 |
| E3b：面积基础 | 在分析层实现地块分数覆盖、椭球水平面积、valid/unknown/各类别面积及归属裁切 | 优先复用现有几何/掩膜函数；按实际共用关系放置小函数 | AOI 面积闭合、相邻 tile 切分前后一致；3857 与 UTM 的投影面积均不能直接作为地面面积；类别未知不记作某一类 |
| E4：查询与分析适用性 | TIFF/VRT 与 cube 的公平点/窗口/整块基准；Xarray 原值/坐标/mask 验收；有已定义分类任务时做独立验证 | 现有 reader 与诊断工具 | 报告冷/热缓存、p50/p95、峰值 RSS、读取量和存储成本；分类按空间/时间独立样本验证；实测后才决定查询重排视图 |
| E5：需求触发的扩展 | SR4/Visual 实测、全球分区、CGCS2000 协同、其他重采样、时间合成或精配准 | 对应现有模块的最小增量 | 每项独立格网/产品/算法身份及验收；不以 SR8 结果替代其他产品 |

验收依赖顺序为 E1 → E2 → E3a/E3b → 对应任务的 E4；各模块的离线实现不等于真实数据验收。DRC 原件已就绪，E2 的存储部分、真实邻域/面积计算一致性、Xarray 和初始本机查询基线通过；下一步完成几何诊断，并按具体任务扩展性能合同，再决定优化。每一阶段仅运行受影响的有效测试及必要回归，失败修复后再继续；不重建已完成的下载/提交框架。

### 11.2 数据前提与资源边界

仓库有 [8 景 SR8 canary 历史回执](evidence/scenes_canary_execution_20260921.md)，其中记载 `local-data/PSScene_canary_W16_007360_20260921`。2026-09-26 前述离线实施阶段的受限环境及宿主只读 `Test-Path` 检查均未见该原路径/`CURRENT.json`；这是当时的可用性记录，不代表目前仍无真实原件。随后 DRC 计划的新原件已完整保存在 `local-data/drc_east_2020_20260926/raw`，主派生库为同级 `cube`；未将历史 canary 回执冒充本次执行。

| DRC 本次冻结与验收项 | 已记录结果 |
| --- | --- |
| 来源快照 | `20260926T134059Z_0828bc8f` |
| 主派生快照 | `416e1ddb0b8a25c1a72f0f2d39ddced7e816fad2428381001d219759cefb7b55` |
| 来源与接收量 | 3 景 SR8＋UDM2，日期 2020-09-17、2020-11-23（同日两景）；2 个真实订单，2,757,487,206 B，低于 3 GiB |
| 主库格网 | EPSG:32735，3 m，2048² tile、512² chunk；4 个 tile、12 个独立 Zarr 切片 |
| 独立采样参考 | 全格网共 768 个窗口、50,331,648 个空间像元，覆盖全部 8 波段及 mask/UDM/QA，`checks_passed=true` |
| 完整派生核验 | CLI verifier 对 12 个 store、每个 436 个文件及解码窗口检查通过 |
| 幂等重放 | 无额外订单或接收字节；派生目录 5,249 个文件的哈希保持不变 |
| 首景分阶段测试 | 独立 `cube_stepwise` 完成 1 个切片→补齐 4 个→重放 4 个，均通过；不计入主库 12 个切片 |

原件 `scene-verify` 对 12 资产通过，`scene-audit` 完成三景局部质量统计；全部三景 TIFF/UDM header 均确认 EPSG:32735、3 m、原点模 3 为零且影像/UDM 格网一致，因此本次真实样本主要覆盖整数对齐的重分块路径。该结论不能外推至任意来源相位，也不证明真实地物的跨期定位一致。原件质量审计发布新 generation，派生计划及基准仍固定上述旧来源快照。

查询对照已完成三种窗口、三景三波段、两条 API 各首次一次与重复三次，共 24 次调用，DN/mask/观测身份全部相等。本机重复中位数：完整 tile 的 TIFF/Zarr 为 3.30/1.13 s，1×1 窗口为 114.50/122.12 ms，64² 为 120.49/122.49 ms；单像元与小窗口未显示加速优势。它是带现有索引/完整性检查的应用 API 基线，未测 OS 冷缓存、稳定 p95 或峰值 RSS，不代表 E4 全部性能门槛完成。12 store 的 Xarray 窗口回读通过；完整方法、存储字节及限制见 [DRC 真实数据回执](evidence/scenes_drc_real_validation_20260926.md)。

这些结果证明真实 SR8 来源上的存储、约定采样与读取一致性，不证明跨日期配准、分类或统计面积估计精度。

E2 后续扩样或几何验收仍须先冻结来源 generation/角色 SHA、所选景及日期、目标格网、最大切片数、输出预算和磁盘余量。`--max-slices 2` 仅限制计划前缀，不保证包含两景，更不保证不同日期；必须检查实际选中的观测与交叠区域，再确定最小样本预算。先完成并核验小样本，再扩大计划前缀；合成 TIFF 不计作 Planet 实测。

### 11.3 科学验收与发布范围

| 验收层 | 方法与指标 | 通过后允许的表述 |
| --- | --- | --- |
| 存储/采样 | 同格网重叠窗口逐值和逐 mask 比较；warp 结果与固定参数的独立参考调用比较；核对源 SHA、完整 chunks、快照与恢复 | 原件可追溯，派生符合约定的采样规则；不声称空间信息无损 |
| 相对配准 | 同产品多日期，在分散的稳定晴空窗口中测量位移，报告样本数、位置、失败匹配、局部偏差、中位数/p95，单位同时用像元和米 | 仅对验收区域、来源组合及任务给出相对配准结论；无独立控制点时不声称绝对定位精度 |
| 面积基础 | 明确计算的是椭球水平面积；检验 `requested = valid + unknown`，明确类别集合时检验 `valid = Σclass_area + unclassified_valid`；与独立几何面积参考比较并检查切分不变性 | 支持约定 QA/归属/边界方法的地图面积统计；不自动成为误差校正面积估计 |
| 分类/变化 | 明确类别、标签日期、波段物理含义和 QA；按空间块/日期划分独立验证，报告混淆矩阵和各类别指标；检验重采样与局部错位的敏感性 | 仅声明经过独立验证的任务适用性；统计面积估计另需抽样设计及不确定性 |

在查看试验结果前，将任务的最大允许局部位移、所需有效覆盖、面积闭合容差和分类指标写入验收清单，注明依据、单位和失败处理；阈值缺失只能发布测量报告，不能自动判为科学验收通过。面积闭合容差须区分数值计算误差与分类误差，不能用一个百分比掩盖二者。未匹配窗口保留为 unknown，不从成功率分母中删除，也不能只报告平均位移。

面积闭合按单次观测及明确 QA/类别策略计算，不把多日期面积相加当作土地面积。完整请求 AOI 是总分母，超出已支持分析域的部分必须拒绝或单列为域外未知面积，不能先裁掉再声称完整覆盖。多类别面积的求和要求类别互斥；概率加权面积另用相应合同。

配准不足时先标记并限定可用范围；若必须精配准，另行冻结参考、变换模型和版本，从原件生成新产品。跨库验收也不自动允许物理反射率解码；在单位/scale 证据确认前，继续公开 raw DN。邻域、面积和分类能力分别发布，各自未通过不应被“cube 已建成”覆盖。

### 11.4 有效测试矩阵

具体测试应覆盖科学正确性和恢复，不以只检查函数返回值代替验收：

| 场景 | 检验点 |
| --- | --- |
| 同格网与整数偏移 | 当前 nearest 结果与来源重叠窗口逐值/逐 mask 比较；未来增加复制分支时，半像元偏移不得进入 |
| 格网边界 | 正/负坐标、tile 边界、跨日期线；非法 affine/尺寸/CRS 明确拒绝 |
| 区域准入 | UTM 经度带、南北半球、适用域；跨带/极区明确处理；显式格网用途和 Basemap 来源核验不被旁路 |
| 重采样 | nearest 与独立 GDAL 参考一致；bilinear 将来启用时用手算样本验证值、支持度、容差和云边缘 |
| 质量 | UDM2/2.1、黑填充、confidence=0、合法分类零值、未知版本、缺 UDM、image/UDM 不同 transform 的显式对齐 |
| 部分覆盖 | AOI 一半在景外时分母仍是完整 AOI；真实有效零值不能变成缺测；空交集有明确状态 |
| 同日/修订/补历史 | 同日两景不覆盖；同景两 revision 可回读；补旧日期不修改已提交 store |
| 块接缝 | 分块结果与整幅小样本参考一致；插值 halo 不产生 seam |
| 邻域与归属 | 同观测邻居拼接与大窗口参考一致；缺邻居、场景边缘和云不变为有效零；核心重复计数为零 |
| 面积 | 带洞/细长/跨 tile 地块、部分覆盖、未知类别；椭球面积参考、分割前后闭合及误差容差；跨带扩展后再检验分区边界 |
| 时间 | 不同 UTC offset 排序、结束边界、缺失时间、无时区时间行为固定 |
| 故障注入 | 写 chunk、写 manifest、rename、SQLite commit、Parquet 发布、指针替换处强制终止，恢复无半成品可读 |
| 并发与损坏 | 重复 slice 不重复写；进程终止不留下永久锁；删 chunk/改 metadata 能被检出，不能默默返回 fill |
| 快照 | 原 generation 读值不变；新 snapshot 行数/哈希/引用与账本一致；来源修订不会污染旧 cube |
| 资源 | 增加观测数不导致构建内存线性随总时相增长；超预算有界停止；记录实际压缩率，避免预设加速倍数 |

同格网直接复制必须与来源窗口逐像元一致；发生重投影的 nearest 须与固定相同坐标变换、nodata 和 mask 参数的独立参考结果一致，不能要求与未变换的原始整幅 TIFF 一一对应。浮点插值的绝对/相对容差必须按 DN 或反射率单位预先规定，不用宽松统一阈值掩盖掩膜、相位或缩放错误。验证报告同时注明软件版本、输入 SHA、目标格网、QA 策略、实际样本量和失败项。

## 12. 后续时间合成与统一查询

原始观测时序是基础产品。日/月/季/年合成另有 product ID，记录参与的 source observations、筛选规则、质量排序、同分决策、有效观测数和逐像元来源。最简单可审计的首个合成可选择每像元最佳有效观测，并让整个光谱向量来自同一景；不得逐波段各取最优却不记录这件事。

中位数等统计合成通常无法用单一 source-scene 索引完整表达，应记录参与集合、计数与算法，不能伪装成一次真实成像。由 Scenes 合成的半年影像也不等于 Planet 官方半年 Basemap。

Basemap 与 Scene cube 的查询层可以统一 `product/grid/time/provenance/validity` 字段，但物理归档仍分开，Basemap 合成时间区间与 Scene acquisition 瞬时保持不同类型。只有显式选择同一目标格网，且明确可比波段和辐射含义，才允许像元级联合运算。

最终验收目标是：**任意已发布时序都能定位到固定格网、具体原件、处理规则和质量依据；同日多景不丢失，产品/修订不混淆，中断可恢复，旧快照可复现。**

这仍只是可靠数据基础。正式声明支持快速像元服务、分类或面积估算，还须通过 [下游性能、科学与统计实验矩阵](scenes_grid_downstream_review.md#8-必须实施的验证而非仅完成读写测试) 中对应任务的验收，不能用像元读写一致替代分类泛化或面积误差验证。
