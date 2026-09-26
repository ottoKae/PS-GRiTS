# 仓库能力与格网时序存储评估

审查日期：2026-09-26。依据当前源码、测试和仓库中的执行回执；历史 canary、离线实现与本次 DRC 真实数据验收分别标注。

## 结论

PS-GRiTS 已有 Basemap 完整 Quad 和 PSScene 完整景归档；`basemap-*` 支持不同产品/周期的原生 Zarr＋Parquet，原月度 B0 路径独立保留。**Scenes 已实现独立格网 Zarr＋SQLite＋Parquet 的最小闭环**：冻结本地来源快照，分块写入观测×tile，发布索引，再按点/窗口读取。原始 TIFF 保留；派生步骤不新增 Planet 订单。

**DRC 真实 SR8 的存储/采样一致性与幂等重放已通过**：3 景、两个日期、4 个 UTM tile、12 个 Zarr 切片。该结果不等于跨期配准、分类或统计面积精度通过，详见 [真实数据回执](evidence/scenes_drc_real_validation_20260926.md)。

新 Basemap 入口没有月度白名单，账户目录实际提供的季度、半年、年度及自定义主影像可走通用路径；已完成离线验证、[真实月度测试](evidence/basemap_native_smoke_20260926.md)及[真实季度与同归档隔离测试](evidence/basemap_multicadence_smoke_20260926.md)。当前账户目录没有半年/年度 Mosaic，其他产品尚未逐类线上验收。主影像与独立附件的支持边界见 [多产品实现契约](basemap_multicadence_design.md)。不能把所有 Planet Scenes 产品视为已支持，README 表中分别注明 profile 与验收范围。

## 当前管线与模块

| 阶段 | Basemap 新通用管线 | Scenes |
| --- | --- | --- |
| 产品发现 | `basemap-catalog` 支持 series、独立 Mosaic、全部可见目录和可选时间窗口 | `catalog` 按 AOI、采集时间检索 PSScene，保留无 SR8 的历史候选 |
| 冻结计划 | `basemap-plan` 冻结产品/Mosaic/Quad、窗口关系与预算；未知产品按 Mosaic 隔离 | `scene-plan` 冻结下载；`scene-cube-plan` 另冻结源快照、格网、处理、输出预算 |
| 下载 | `basemap-fetch` 直接获取完整 Quad 主影像，不下 Orders | `scene-fetch` 按冻结 profile 批量提交 Orders，恢复已有订单 |
| 影像存储 | 每个来源版本独立无损 Zarr，真实格网/波段/掩膜；临时 TIFF 清理 | 原始 TIFF/XML/JSON；可另建每个观测×tile 独立 Zarr 派生库 |
| 索引和状态 | SQLite＋单表 Parquet 不可变快照＋`index/current.json` | 原件七表 Parquet；派生独立 SQLite＋单表 `slices.parquet` 快照 |
| 读取 | `read_timeseries()` 显式选择产品/版本，同格网与波段时堆叠；当前完整读入内存 | 原件窗口/有限内存格网读取；派生 `CubeReader.read_window/read_points/read_neighborhood` |
| 核验与质量 | `basemap-status`、`basemap-verify`；独立附件及云量尚未接入 | 原件 `scene-verify/scene-audit`；派生 `scene-cube-verify` 检查文件及解码窗口 |
| 展示 | 新分段库可通过 Python reader 读取；旧月度 Visual 仍用 `tooling/preview_zarr.py` | `scene-preview`，按 profile 解释波段 |

公共检索和 CLI 位于 [core.py](../src/psgrits/core.py)、[cli.py](../src/psgrits/cli.py)。新 Basemap 位于 `basemap_plan.py`、`basemap_download.py`、`basemap_archive.py`，复用 [cube.py](../src/psgrits/cube.py) 和 [resource_guard.py](../src/psgrits/resource_guard.py)。旧管线位于 `quads.py`、`b0_archive.py` 等模块。Scenes 的产品、订单、归档、索引、读取、质量分别位于 `src/psgrits/scene_*.py`。

这不是通用的多卫星数据下载器：目前检索入口区分 `basemaps` 和 `scenes`，Scenes 的 item type 固定为 `PSScene`。

## Basemap：周期、产品和存储的区别

**月度、季度等是来源产品的合成周期；查询窗口是筛选范围；年度 Zarr 是本地存储分组。** 查询 2025 年全年可以下载其中的月度 Mosaic，不会自动得到一份全年合成影像。

以下月度限制仅适用于旧 `catalog → quad-*`，不适用于新 `basemap-*`：

- `core.catalog()` 对非空且不是 `1 mon` / `1 month` / `1 months` / `monthly` 的 interval 报错。
- `quads.plan_quads()` 用 `period_start[:7]` 建立月份身份；`--batch-months` 只控制本地批次分组。
- B0 和 legacy 的年度基库都固定 12 个月槽位，legacy 修订库可使用单槽。月份缺失、未提交和有效零值是不同状态。
- interval 缺失时的校验较弱，不代表已经支持其他周期；不能靠手工候选或去掉一个判断来宣称多周期归档完整。

Planet 官方当前标准周期包括周、双周、月和季。具体系列取决于账户与区域，不能无条件推断存在半年或年度成品。[官方产品](https://docs.planet.com/data/imagery/mosaics/)、[Basemaps API](https://docs.planet.com/develop/apis/basemaps/)

旧命令存储后端有以下边界；新通用分段库另见实现契约：

| 后端 | 保存内容 | 适用边界 |
| --- | --- | --- |
| `--format zarr --zarr-layout b0` | 原 JPEG RGB 块、独立无损 Alpha/mask、年度时间轴 | 针对兼容的 4 波段 JPEG tiled Visual TIFF；当前实现要求特定块布局，不能直接用于 SR8 |
| `--format zarr --zarr-layout legacy` | 解码后的原生像元与 mask | 按源波段和 dtype 写入，但仍有月槽约束；其他产品需另行兼容性与真实验收 |
| `--format cog` | 供应商交付的 TIFF 文件字节 | 保留原件，不重新编码；本管线的来源计划仍是月度 |

直接 `quad-fetch` 只获取主影像，不附带 UDM2。`quad-run` 有识别 UDM2、旧 UDM、sourcetrace 和元数据附件的路径，但是否存在这些交付件取决于产品。Visual Alpha 能表达覆盖，不能生成云掩膜。已有真实存储证据见 [B0 决策记录](evidence/zarr_ab_decision_20260920.md) 和 [生产执行回执](evidence/b0_production_execution_20260920.md)。

本轮通过独立的目录、计划、来源/版本身份、观测分段、读取和核验实现多周期主影像支持。新存储不把季度/跨年来源塞进月份槽；未知时间保持未知，nominal 区间不凭空推断。

完整的查询示例、产品隔离规则、时间字段、Zarr 分段、Parquet 表、恢复协议和验收阶段见 [Basemap 多产品、多周期实现方案](basemap_multicadence_design.md)。

## Scenes：可以下载哪些产品

产品映射由 [scene_products.py](../src/psgrits/scene_products.py) 的 `PROFILES` 定义：

| Profile | Orders bundle | 影像波段顺序 | 必需交付角色 |
| --- | --- | --- | --- |
| `sr8`（新管线默认） | `analytic_8b_sr_udm2` | coastal blue、blue、green I、green、yellow、red、red edge、NIR | SR TIFF、UDM2、XML、item JSON |
| `sr4` | `analytic_sr_udm2` | blue、green、red、NIR | SR TIFF、UDM2、XML、item JSON |
| `visual` | `visual` | red、green、blue（当前要求 3 个影像波段） | Visual TIFF、item JSON；不要求 UDM2/XML |

这些 profile 都已经接入新管线，目前真实执行证据仍限于 **SR8＋full_scene**：历史 canary 为 8 景、32 资产、约 6.01 GiB 接收量；本次 DRC 另完成 3 景、2 个订单、2,757,487,206 B 接收量（低于 3 GiB），并完成真实格网派生核验。SR4/Visual 的产品映射与下载路径已存在，不能用 SR8 回执替代其真实验收。见 [历史 canary 回执](evidence/scenes_canary_execution_20260921.md) 和 [本次 DRC 回执](evidence/scenes_drc_real_validation_20260926.md)。

一个计划只使用一个 profile；多产品分别建计划，底层相同字节对象可共享。当前新命令只支持完整景，不支持共享 AOI clip，也未开放其他 PSScene bundles 或其他 item types。8 波段不是所有历史 Scene 的固有属性；不可用时不能静默替换 SR4 或补零增加波段。[PlanetScope 规格](https://docs.planet.com/data/imagery/planetscope/)、[官方产品包](https://docs.planet.com/develop/apis/orders/product_bundles/)

旧 `download --bundle` 是另一条按 AOI 裁剪、按订单保存的入口，默认仍为 SR4；它不等同于新 `scene-plan → scene-fetch` 的完整景与 Parquet 归档。

## Scenes 格网时序 Zarr＋Parquet 的当前实现

使用方法见 [运行指南](scenes_cube_usage.md)，完整约定与后续任务见 [设计文档](scenes_gridded_zarr_design.md)。输入是现存完整 Scene 归档，目标可选择固定区域 UTM 3 m、明确 geobox，或某份已验证 Basemap representation 的完整格网。源影像和 UDM 共同 nearest 对齐，逐波段有效性、质量已知性、晴空标志分别保存。

| 模块 | 已实现 |
| --- | --- |
| `scene_cube_plan.py` | 验源快照/计划/AOI，冻结实际 header、软件、格网与预算；schema 2 区域 UTM 准入与用途；产品和切片身份；同日多景、原点稳定、迁移可复用 |
| `scene_reader.py` | 严格 UTC/目标格网校验、有限来源窗口迭代；同步影像/mask/UDM；原件时序读取有结果预算 |
| `scene_quality.py` | 使用实际影像有效性、完整 AOI 分母与合法 UDM 共同语义；未知质量不视为晴空 |
| `scene_index.py` | 原件七表发布使用显式一致读事务和 OS 锁；校验 manifest、表 SHA/schema/行数、关系与路径 |
| `scene_cube.py` | 每观测×tile 不可变 Zarr，读回核验、SQLite 提交、Parquet 发布及重跑恢复 |
| `scene_cube_reader.py` | 固定快照，按产品/格网/UTC 时间过滤，受预算点/窗口读取，批量点按 chunk 合并；同观测 UTM 邻域读取；请求 chunk 校验 |
| `scene_fetch_cube.py` | `scene-fetch --cube-output` 在本批 TIFF 核验后自动建库；冻结批次恢复，Zarr 失败保留原件；也可分别执行 |
| `scene_area.py` | 有界地块窗口的分数覆盖与椭球地图面积，合法类别 0、缺测、未知分类分开；无统计误差校正或模型训练 |

派生库使用独立 `scene-cube.json` 与 `scene-cube.sqlite`，Zarr 位于 `cubes/<产品哈希前16位>/<格网哈希前16位>/<完整slice_id>.zarr`，索引位于 `index/snapshots/<generation>/slices.parquet`。每个 store 的 `image` 为 `(1,B,H,W)`；逻辑时序由索引组成，同一天不压成单槽。完整路径、数组和 CLI 示例见运行指南。

影像保持来源 DN；scale/offset/unit、源资产 SHA 和处理策略记录在冻结计划及切片 `metadata.json`。当前没有自动反射率转换。`CubeReader` 的 `observed` 仅检查影像有效性，`clear-only` 还要求质量已知且晴空；原件 reader 对应前一种策略名为 `valid-only`。Visual 缺质量时 `clear-only` 全部掩蔽。

离线阶段以 SR8 合成档案联调，已通过单 store 的 Xarray 原值/默认 CF 解码回读；当时未找到历史 8 景归档原路径。随后本次 DRC 新下载的原件已保存在 `local-data/drc_east_2020_20260926/raw`，因此不再以缺少真实原件阻塞派生验收。历史可用性记录与 [离线执行记录](evidence/scenes_grid_workflow_execution_20260926.md) 继续保留。

本次真实 3 景来自 2020-09-17 和 2020-11-23（同日两景），派生到 EPSG:32735、3 m、2048² tile、512² chunk。12 个切片的完整格网独立 GDAL 参考检查覆盖 768 个窗口、50,331,648 个空间像元，全部 8 波段及 mask/UDM/QA 的 `checks_passed=true`；CLI verifier 对每个 store 的 436 个文件及解码窗口检查通过。重放未新增订单或接收量，派生目录 5,249 个文件的哈希不变；首景另通过 1→4 切片及重放的分阶段测试。冻结的来源/派生快照和检查范围见 [DRC 真实数据回执](evidence/scenes_drc_real_validation_20260926.md)。

原件 `scene-verify` 已通过全部 12 资产，`scene-audit` 完成三行质量统计；三景 AOI 有效覆盖率为 100%、99.912976%、100%。12 个真实 store 的 Xarray 窗口回读也已通过。三景同窗三波段的 24 次 API 对照返回一致，本机重复中位数：完整 tile 为 TIFF 3.30 s / Zarr 1.13 s，单像元为 114.50 / 122.12 ms，小窗口未显示加速优势；这不是冷缓存或全规模性能合同。

以上是 E2 的存储、采样和读取一致性证据，不能外推为全部来源无需重采样，也不能替代跨日期几何验收。SR4/Visual、完整 CF/GeoZarr 符合性、真实配准、分类与统计面积精度仍待独立验收，范围和回执见上述真实数据记录。

全球可以统一索引和规则，但原始 GSD、地面像元尺度与光谱响应不保证一致。本版不自动跨 UTM 区或日期线拼接，也不产生时间合成。原始 TIFF 与派生 Zarr 会增加占用；未实测前不承诺压缩率或加速倍数。科学和性能验收合同见 [34 组开源证据与下游评审](scenes_grid_downstream_review.md)。

## 实施前审查与当前边界

下表保留实施前问题，并标明本轮处理状态；历史描述不代表修复后的行为。

| 位置 | 实施前发现 | 当前状态与边界 |
| --- | --- | --- |
| `core.catalog()` | 资产/权限提示固定按 SR8＋UDM2 | 未改变；SR4/Visual 不能仅据该提示判定资格 |
| `scene_index._window_rows()` | `eligible_scene_count` 等于候选景数 | 未改变；不是已确认有权限且产品齐全的景数 |
| `scene_orders.fetch_plan()` | 待处理集合和批次大小影响请求身份 | 可显式冻结本批 Scene 集合；双输出工作流固定批次用于恢复；单独调用仍须保持相同请求身份 |
| `scene_quality.audit_observation()` | nodata 来源和裁切分母会高估覆盖 | 已修复真实掩膜与完整 AOI 分母，增加 UDM 合法性/格网校验；正式地类面积另需面积权重与误差验证 |
| `scene_reader.read_scene_timeseries()` | 只有影像双线性堆叠，无共同 mask/预算 | 已改为 nearest 分块来源、共同质量与有效性，限制返回数组预算；持久化由独立 cube writer 负责 |
| `scene_index` / `scene_verify` | 仅确认快照存在不足以证明索引完整 | 已补 manifest/七表哈希、schema、关系、路径校验；派生文件及像元由 cube verifier 另验 |
| 验收范围 | 真实 SR8 原件 canary 不等于派生验收 | 离线测试及本次 DRC 真实 SR8 的 12 切片存储/采样/重放验收通过；其他 profile、完整 CF/GeoZarr、跨期配准与下游性能/科学精度仍各自验收 |

[原件实现方案](scenes_tiff_parquet_implementation.md) 与 [历史本地回执](evidence/scenes_local_execution_20260921.md)、[真实下载回执](evidence/scenes_canary_execution_20260921.md) 保留原阶段证据；当前派生用法以 [Scenes cube 指南](scenes_cube_usage.md) 为准。
