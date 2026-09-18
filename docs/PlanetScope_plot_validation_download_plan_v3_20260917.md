# PlanetScope 有限样地论文验证：下载计划 v3.1（先筛选时间，再下载）

日期：2026-09-17。当前状态：方案与官方接口核验完成；尚无账户权益、实际样地边界和目标日期清单，未提交订单、下载影像或实现客户端。

当前目标是为有限样地建立可复核的采伐前后影像证据。**采用“指定 polygon 与时间 → 检索产品目录 → 选择下载清单 → 裁剪 GeoTIFF → 保留交付 CRS → 记录事件时间区间”。月度 Basemap 用于筛查，选定事件窗口的 PSScene 用于定年；两者都在下载前筛选时间。暂缓 Zarr、统一分析格网和持续订阅系统。**

本次修订将时间选择作为主入口：支持任意日期区间、离散月份及不同样地的不同窗口。先查目录再下载，事件前后 ±2 月/±60 天仅作为可选快捷模板，不自动覆盖用户指定范围；查不到足够证据时生成补查建议，默认不向外扩展或自动补单。

本文件是当前阶段的执行依据。[v1](PlanetScope_GRiTS_design_20260917.md) 和 [v2](PlanetScope_product_API_CRS_grid_review_v2_20260917.md) 保留为规模化扩展与产品规格资料；其中区域格网、日尺度数据立方体等要求不用于本轮样地验证。以下 buffer、窗口和批次数值都是试点建议，不是 Planet 平台限制或已经验证的最优参数。

## 1. 本阶段的设计决策

| 项目 | 本轮采用 |
| --- | --- |
| 研究单位 | 已确定的样地 polygon；局部采伐必要时另存受影响子区域 |
| 时间选择 | 一个样地可对应多个不连续窗口；Basemap 与 Scenes 可分别指定 |
| 下载单位 | 一个固定下载 polygon × 已选中的明确 mosaic/Scene ID |
| Basemap 用途 | 比较冠层状态，发现值得核查的时段，安排 Scene 获取 |
| Scenes 用途 | 提供真实拍摄时间及明确的前后状态，约束事件日期 |
| 本地格式 | 供应商交付 GeoTIFF/COG，连同质量、来源和元数据文件 |
| CRS/像元 | 保留每个交付文件的 CRS、像元间距和像元排列；读文件头登记 |
| 自动化 | 两阶段：先检索并生成可编辑清单，再按选中 ID 提交小订单、下载、校验 |
| 索引 | 时间配置与候选清单，加三张证据表、订单记录和资产元数据；单进程管理即可 |
| 暂缓 | 自建 tile 网格、Zarr、跨日期栅格堆叠、Webhook、云桶、长期订阅 |

“不设计统一格网”不等于影像没有格网：GeoTIFF 本身已有投影、transform 和行列数。当前只记录并使用它们，不额外定义覆盖整个研究区的共同像元体系。

## 2. 先确认两种产品都可获取

正式下载前，针对样地和年份完成一次轻量目录查询：

1. 列出账户可访问的 Basemap series、实际月份及产品类型；确认目标区域有覆盖。
2. 查询同区域、同年份的 PSScene，并核实所需资产的下载权限与可用性。
3. 分别确认 Basemap 和 Scenes 的计费/配额条件，登记按实际下载边界计算的面积。Basemap 权益不能代替 Scenes 权益。

月、季等合成周期通过 Basemaps 的 series/mosaic 组织，不需要各写一套 API。当前只选择一个合适的月度系列，记录其完整标识；不从名称猜测年份覆盖或把季度产品自动当月度产品。[P01][P02]

**首选方案的前提是已有合适的 Basemap 权益，或新增成本可以接受。** 如果少量样地需要为 Basemap 额外购买不合适的区域套餐，则直接按事件窗口获取 Scenes 也成立；无需为了流程形式完整而先购买 Basemap。具体成本须由账户或合同确认，不能由本地 TIFF 大小推算。

### 2.1 时间输入与检索、下载的分离

时间配置先用一张 `time_windows.csv`，每行是一个样地的一段查询窗口。`source_kind` 取 `basemaps` 或 `scenes`，同一样地可有多行。下面仅为结构示例，不代表实际研究时间：

| window_id | plot_id | source_kind | start_date | end_date |
| --- | --- | --- | --- | --- |
| W01 | P001 | basemaps | 2021-01-01 | 2021-03-31 |
| W02 | P001 | basemaps | 2021-07-01 | 2021-07-31 |
| W03 | P001 | scenes | 2021-02-10 | 2021-03-20 |
| W04 | P002 | basemaps | 2022-05-01 | 2022-06-30 |

可将统一时间范围批量应用到所有选中样地，也可逐样地设置；实现时先展开为上表，避免多层配置优先级。选择 `2021-01、2021-03、2021-07` 等离散月份时，转换成各月完整日期范围。不同窗口不填补中间空缺。

输入日期默认指 UTC 日历日，起止日均包含；内部转换成左闭右开区间 `[start_utc, end_exclusive_utc)`。例如截止 `2021-03-20`，API 上界为 `2021-03-21T00:00:00Z` 且不包含该时刻，避免漏掉截止日白天。若输入当地时间，必须注明时区后再转 UTC。

**阶段 A：检索与选片。** 只获取目录 JSON，必要时查看有权限的预览。输出 `candidates.csv`，每行对应一个样地/AOI 的一项候选产品，包含 `candidate_id, window_ids, plot_id, aoi_id, source_kind, source_id, mosaic_name, acquired_utc, period_start, period_end, footprint_overlap, scene_cloud_cover, assets_available, download_permission, selected, selection_reason`。尚不能确认的局部清晰度保持未知，不能把整景云量冒充样地云量。检索不创建 Orders，也不激活或下载全分辨率影像；不把目录查询描述成不受账户限制或必然免费。

可以按明确规则选中窗口内全部合格月份/Scenes，也可以在 CSV 中进一步勾选具体产品；**逐景手工勾选不是必需步骤**。执行下载时冻结选中行的快照；下载阶段只使用这些明确 ID，不临时重新搜索后把新增结果一起下单。

**阶段 B：按清单下载。** 对 `selected=true` 且权限/资产检查通过的产品生成裁剪订单。先展示本批 AOI、时间、产品类型、产品数和已知配额估算，再执行同一批次；无需另建审批系统。未知成本明确保留未知。重叠窗口命中的同一产品、同一 AOI 与处理参数只获取一次，并保留其多个窗口/事件关联。

第一批下载 Basemap 并判读后，可以重新填写更窄的 Scenes 时间窗口，重复相同的“检索—选择—下载”流程。如果已明确需要哪些 Scenes，也可直接从 Scenes 开始。后续补查仅修改或新增时间窗口；已校验的相同资产可复用。

## 3. polygon 设计：研究边界与下载边界分别保存

建议用一个 `plots.gpkg` 存两个图层：

- `plots`：原始研究样地，保存 `plot_id` 与原边界；这是判断采伐状态的范围。
- `download_aois`：下载边界，保存 `aoi_id`、关联样地、buffer 距离、生成方法和边界版本。

初始建议对样地向外 buffer **100 m**，作为辨认林缘、道路、邻近冠层和位置偏差的背景。试点后可统一调整为 50–100 m 或按样地条件调整，并记录原因。背景区不纳入样地状态判断。对于很小的样地，buffer 会显著增加面积，应在目录计划中同时列出样地面积和下载面积。

buffer 使用适合当地的米制投影或测地方法计算，再将下载边界转换成 **WGS84 经度、纬度顺序的 GeoJSON** 交给 API。不要在经纬度坐标中直接加减“100”，也不要把 Web Mercator 的平面面积当作计费面积或样地真实面积。

首轮默认每个样地单独一个下载 AOI。相邻、背景重叠较多的样地可以合并成一个紧凑 AOI，并在索引中关联多个 `plot_id`；相距很远的样地分开下载，避免用一个大外包矩形包住全部样地。

下载边界需要符合服务约束：控制在 1,500 顶点以内，避免孔洞和重叠的 MultiPolygon，并位于账户授权范围内。复杂研究边界保持原样，另建满足服务要求且覆盖研究边界的下载外包 polygon，记录差异。[P03]

一个 AOI 跨越多个 Quad 或多景覆盖边缘时，允许交付多个 TIFF。**“一个样地对应一组文件”即可，不要求“一个样地每月只能有一张 TIFF”。**

## 4. 月度 Basemap 的下载路线

推荐流程：

```text
Basemaps API：选定 series → 按时间查询 monthly mosaics 目录
    → 核对产品时间范围 → 按明确规则或手工选中 mosaic
    → Orders API：source_type=basemaps，mosaic_name + geometry
    → 显式添加 clip
    → 查询订单结果并用 HTTPS 下载
    → 记录 mosaic/quad、合成时间范围及来源文件
```

Basemaps 的系列列表接口 `GET https://api.planet.com/basemaps/v1/series/{series_id}/mosaics` 支持 `acquired__between` 等时间查询参数。对有限样地，也可以先获取所选 series 的目录，再依据各 mosaic 的 `first_acquired`、`last_acquired` 与请求月份在本地筛选；这只是目录筛选，不会先下载全部 TIFF。由于 Reference 没有充分说明所有边界相交情形，若采用服务端日期参数，应适当放宽目录查询边界并本地复核，不把响应为空直接等同于该月无数据。[P11]

本计划对任意日期窗口采用“合成时间范围与窗口相交”的选取规则：`first_acquired < end_exclusive_utc` 且 `last_acquired >= start_utc`，并检查月度 cadence 与目标月份。缺失时间字段的产品标记待核查，不靠文件名猜日期。若只选了月中几天，最终仍下载相交的整个月度产品，并展示其完整合成期；**按日期选 Basemap 不会将合成内容重新限制到那几天。** 需要日级证据时使用 Scenes。

关键接口差异：`geometry` 负责选中相交 Quad，**单独使用它仍返回整块 Quad**；Basemap 需要 `tools: [{"clip": {}}]` 才裁剪，裁剪范围来自 product 中的 geometry。该裁剪方式不适用于以 `quad_ids` 下单的请求。[P02][P03]

以下是请求构造示意，变量须由已核验的目录和边界提供；不是可以直接提交的完整脚本：

```python
basemap_request = {
    "name": request_name,
    "source_type": "basemaps",
    "products": [{
        "mosaic_name": selected_mosaic_name,
        "geometry": download_geometry_wgs84,
    }],
    "tools": [{"clip": {}}],
}
```

产品选择：以目视筛查为主，已有的普通 Visual 月度产品可以使用；若同等条件下可获得 **4 波段 Normalized SR**，可优先选择以便查看近红外假彩色。无需专门升级 8 波段。Visual 的颜色处理与 Normalized SR 的数值处理不同，后者也不能直接与单景 SR 数值混作同一序列。[P01]

原样保存交付的影像、metadata、sourcetrace 栅格/矢量及可用 UDM2；按 manifest 发现文件，不写死文件名后缀。历史产品的 QA 可用性不同，缺失时明确登记。[P04][P01]

若同一 Quad 内样地很多，且账户下载规则适合，可将“完整 Quad 只下载一次，本地无重采样裁剪”作为替代。第一轮先用服务端 clip，减少本地处理分支；只有实测发现重复交付或配额成本明显不合适时再切换。

## 5. 事件窗口 Scenes 的下载路线

```text
Data API：PSScene + AOI + acquired 时间窗口，分页保存候选目录
    → 核查 Ortho SR、质量资产及下载权限
    → 输出清单，按明确规则或手工选中具体 Scene ID
    → Orders API：scenes + item_ids + bundle + clip(aoi)
    → HTTPS 下载影像、质量层和原始元数据
```

Scenes 的日期筛选针对实际拍摄时间 `acquired`，而非入库时间 `published`、更新时间或下载时间。Data API 的 `DateRangeFilter` 与 AOI 过滤结合，读取所有分页；相邻、不连续窗口的结果按 Scene ID 及下载 AOI 去重。以下为一个日期过滤片段，需与 polygon 条件组合到完整查询：[P10]

```json
{
  "type": "DateRangeFilter",
  "field_name": "acquired",
  "config": {
    "gte": "2021-02-10T00:00:00Z",
    "lt": "2021-03-21T00:00:00Z"
  }
}
```

本轮默认 **4 波段 Ortho Surface Reflectance + UDM2**，bundle 为 `analytic_sr_udm2`，足以提供 RGB 与 NIR。8 波段确有用途或账户只提供相应资产时再选 `analytic_8b_sr_udm2`。不要用 `analytic_udm2` 代替 SR；也不要选择需要自行正射处理的 Basic 产品。[P05][P06]

```python
scene_request = {
    "name": request_name,
    "source_type": "scenes",
    "products": [{
        "item_ids": selected_scene_ids,
        "item_type": "PSScene",
        "product_bundle": "analytic_sr_udm2",
    }],
    "tools": [{"clip": {"aoi": download_geometry_wgs84}}],
}
```

这两类订单共用 `POST https://api.planet.com/compute/ops/orders/v2`。本轮省略云 `delivery` 和 `hosting`，通过 `GET .../orders/v2/{order_id}` 获取下载结果即可，无需公网服务器。轮询只持续到当前有限订单结束。[P07]

先检查 bundle 完整性再下小订单，默认保留 `full` 行为。若采用 `partial`，必须逐项核对遗漏，不能以订单完成代替每个请求项均已获取。[P02]

历史日期需单独处理：UDM2 自 2018 年 8 月起全球提供，部分早期区域较早可用，之后也有少量缺失。缺 UDM2 时不应反复提交同一不可用 bundle；按实际资产选择明确标注的替代交付方式，必要时直接下载可用 Ortho 资产后本地裁剪，并以人工质量判读补充。缺质量层不自动等于缺影像，也不自动等于影像可用。[P08]

## 6. 日期窗口与补下载策略

**以显式时间窗口为准。** 不要求先下载完整年份或全部月度产品，也不强制围绕算法事件日期选片。先区分验证范围，再决定是否需要连续月度覆盖：

| 验证范围 | Basemap 时间范围 | 能支持的结论 |
| --- | --- | --- |
| 当前优先：指定时段/有限事件核验 | 用户指定日期或离散月份；候选事件前后各 2 个月可作为快捷模板 | 所选时段中事件是否有光学证据、日期能被约束到多窄 |
| 样地完整历史/漏检核验 | 覆盖该样地整个声明验证期，尽可能逐月检查，保留缺月 | 给出更完整的事件历史；总体精度仍需适当抽样设计 |

Basemap 月份表示产品期，同一幅图和同一样地内可以存在多个来源日期。一个月看起来完整、下一个月出现裸地，只产生“值得核查的状态差异”，不能直接把采伐定为后一个月；provenance 可用于定位来源，但样地中心一个点的来源日期不能代表整个 polygon。[P09]

需要补选 Scenes 时，可使用以下辅助策略；它只生成候选建议，不能自动改变已选下载范围：

1. 已有明确起止日期时直接采用；没有明确日期时，可套用候选日期前后各 **60 天**，或覆盖两个 Basemap 状态的来源日期并各留约 30 天余量的模板。最终日期写入 `time_windows.csv`。
2. 首批通常挑选 **2–4 景**潜在前后观测，优先寻找同一空间对象的清晰完整冠层和清晰冠层移除状态。此数量只是小批次起点，不保证一定足够。
3. 若某端缺失，可建议向外增加 30 天；若两端已找到，优先建议补查两端之间的 Scenes。将需要的窗口另存后重新检索、选择，再执行新批次，不在下载过程中自动扩展；同时检查是否已经跨入另一轮采伐。
4. 本轮默认不自动扩展。若以后启用按规则补查，应明确最大时间范围、Scene 数量和配额上限；到达上限后保留宽区间或单侧证据。
5. 预先指定月尺度目标，例如区间宽度不超过 30 天，同时保存真实区间；即使宽度小于 30 天，跨月区间也不能无条件归入唯一月份。报告时按明确的区间匹配规则评估算法日期。

以上数值都是可修改的模板。已知的 SAR 候选日期可以用于安排获取，但不能作为光学参考真值；判读时尽可能先记录影像状态，再比较算法日期。离散月份之间没有检查过的时段保留为未知，不能因首尾两景都有绿冠层就认定中间没有采伐。

若论文要验证“哪些地点多次采伐、次数及间隔”，所选窗口需覆盖声明的历史范围及事件间过程；只下载几个候选事件窗口只能支持局部核验。`validation_start/end` 只是验证期外包范围，实际检查时段与空缺应由时间窗口清单和观察记录共同给出，不能把最早、最晚影像之间全部视为已检查。

对热带小样地，不建议把整景 `cloud_cover < 20%` 设为硬性前提。先列出窗口内覆盖样地的候选，再结合可访问预览、质量资产和实际样地区域筛选，记录未选原因。局部可用比例以原始样地为分母，不能用大场景或整个 buffer 的晴空比例替代；局部云遮住关键变化区域时，即使总晴空比例高也可能无法判读。

## 7. CRS、裁剪和后续分析的边界

| 对象 | 预期空间表达 | 本轮处理 |
| --- | --- | --- |
| API polygon | WGS84 经度/纬度 GeoJSON | 只作为空间请求，不决定输出 CRS |
| 常见 L15 月度 Basemap | EPSG:3857；投影坐标像元间距约 4.77 m | 保留原交付规格，实际 CRS 和像元间距以文件头为准 |
| PSScene Ortho SR | WGS84 / UTM，通常 3 m 输出像元 | 每景登记实际 EPSG/transform；不强制所有样地一个 UTM 分区 |

Basemap 的 4.77 m 不是全球恒定地面尺寸；这里描述常见 L15 产品。PSScene 的 3 m 是正射产品输出间距，也不代表跨日期绝对位置完全一致。[P01][P06]

订单仅选择 clip，保留供应商交付 CRS 和像元间距。裁剪会改变范围、行列数及左上角位置；第一批实际文件需要核对这些属性。这里的“原始 CRS”指所选正射/拼接产品的交付 CRS，不是传感器未经处理的原始坐标。

GeoTIFF 仍是矩形像元阵列，polygon 以外通过 nodata/有效性掩膜表达。若本地裁剪，则将窗口对齐到源像元边界，保持源 transform 的像元相位；不要为“裁到边界”引入重投影或插值。掩膜与主影像必须正确对应，nodata、Alpha 和云掩膜分别解释。

GIS 中可以同时查看 3857 Basemap 和 UTM Scenes，由软件进行显示转换，并把同一研究 polygon 转换到各影像 CRS。原交付文件保留不动；仍需利用道路、稳定林缘等地物检查位置偏差，避免把错位当作窄条采伐。

**以后只有做跨期逐像元差值、联合分类或与 S1/S2 像元严格对照时，才建立该样地所需的共同分析格网。** 相同 EPSG 和“3 m”不保证行列可直接相减。届时生成局部派生 TIFF 即可，仍然不必立即上 Zarr；简单的逐景 polygon 统计也不要求事先把全部影像重投影，但需处理覆盖差异和边界误差。

## 8. 本地文件与最小记录

建议实际数据根目录与代码分开，由配置指定。下面是未来落地结构，不表示这些数据已经存在：

```text
PlanetScope_plot_validation/
  aoi/plots.gpkg
  config/time_windows.csv
  searches/<search_id>/query.json
  searches/<search_id>/results.json
  searches/<search_id>/candidates.csv
  index/plots.csv
  index/observations.csv
  index/events.csv
  requests/<request_hash>/request.json
  requests/<request_hash>/receipt.json
  requests/<request_hash>/selected_candidates.csv
  downloads/<order_id>/...供应商原文件与 manifest...
  metadata/<order_id>/raster_inventory.json
  review/...带样地与观察 ID 的截图或判读工程...
```

时间配置和候选清单是下载输入，三张业务表记录实际证据，两者不混用。检索快照独立保存，即使未下载也保留命中和未选原因；订单保存所用选中行及 `search_id`。保留交付文件名和订单层次，一个下载文件可以关联多个样地/事件，不按每个事件重复复制。三张证据表如下：

| 表 | 一行代表什么 | 最少字段 |
| --- | --- | --- |
| `plots.csv` | 一个研究样地 | `plot_id, aoi_id, geometry_layer, geometry_feature_id, buffer_m, geometry_version, validation_start, validation_end` |
| `observations.csv` | 一个样地对一个产品时相的观察 | `observation_id, plot_id, source_kind, scene_id/mosaic_id, product_type, acquired_utc, period_start, period_end, order_id, asset_paths, coverage, quality, state, note` |
| `events.csv` | 一个候选事件或稳定对照窗口 | `event_id, plot_id, record_type, candidate_start, candidate_end, target_geometry_ref, before_observation_id, after_observation_id, t_last_intact, t_first_removed, interval_days, evidence_result, note` |

Basemap 行的 `acquired_utc` 留空，使用产品时间范围及 provenance；Scene 行保存实际 acquired UTC。不要把月份第一天或下载时间填成影像拍摄时间。同一观察跨多个 Quad 时使用多个文件路径；同日多景保留各自 Scene ID，不伪装为单景。

`candidate_start/end` 保存输入的待核验事件窗口或稳定对照期，与独立光学判读得到的 `t_last_intact/t_first_removed` 分开；稳定对照行不强行填写事件日期。

`raster_inventory.json` 从实际文件头提取每个资产的相对路径、CRS/EPSG、transform、shape、dtype、波段含义、nodata/Alpha、供应商注明的缩放规则、校验和及执行的处理操作。供应商 JSON/XML、质量层、provenance 和 manifest 一并保存，截图只作为展示材料。

`receipt.json` 保存 request hash、order ID、状态、提交/下载时间和异常。hash 基于规范化后的实际请求（包括 geometry、产品、处理参数），并在提交前落盘；取得 order ID 后立即更新。POST 超时且不确定是否已创建时先核查已有订单，不直接重发。重跑优先复用已校验文件。

## 9. 下载完成与论文证据是两种检查

技术完成检查：

- 等待订单终态并核对 manifest，按文件大小和提供的哈希检查下载；链接过期时重新 GET 订单刷新。[P04][P07]
- 实际打开 TIFF；检查波段、CRS、样地覆盖及 QA 对应关系。只返回辅助文件、整块 nodata 或部分覆盖都要如实登记，不能标成完整样地已获取。
- 对请求项和已收到项逐一对账；保留权限不足、资产缺失、下载失败和无可用像元等原因。

论文证据检查：

- 观察状态使用 `intact / removed / partial_removal / regrowth / uninterpretable`，质量原因另记；云遮挡、无覆盖及下载失败不能作为未采伐证据。
- 对同一空间对象具有清晰前后观测时，记录 **`t_last_intact < t_event ≤ t_first_removed`**。只有一端则保存单侧约束；不能用快速恢复后的绿冠层倒推期间没有采伐。
- 局部采伐记录涉及的区域；必要时增加受影响 polygon，避免把整片样地强制赋成同一事件。同一轮次的多次变化响应不重复计为多次采伐。
- 保留全部已列入的核验对象及不支持/不确定结果。可在已有样地中加入少量稳定期对照；若仅验证检测阳性案例，结论限定为这些案例的证据支持程度，不报告据此估算的总体准确率或漏检率。

## 10. 最小试点及扩大条件

建议先选 **3–5 个样地**，覆盖一个清晰变化案例、一个多云案例，以及条件允许时一个跨 Quad/局部覆盖案例。先对其指定日期生成目录和下载清单，再获取选中月度产品与首批 Scenes，验证以下闭环：

1. 目录检索可单独完成而不提交订单；不同样地的窗口、离散月份及截止日处理正确。
2. 两类产品权限、真实可用日期与实际配额消耗均已查明；未选中和窗口外产品没有意外下单，空结果的原因有记录。
3. polygon 裁剪、CRS、质量层与来源文件可在本地正确读取。
4. 至少一个事件得到明确的两端约束；多云案例能正确保留不确定结果。
5. 任务中断后可续取已有订单，重新运行不会重复下单或覆盖已验证证据。
6. 统计每个样地的实际下载面积、景数、文件大小与人工判读时间，再确定剩余样地批次。

初期一个下载进程、一个活动订单、少量并发文件传输即可。预算控制使用配置中的样地列表、月份范围、Scene 总数和账户配额上限；基于真实试点测量估算规模，不承诺固定压缩率或裁剪计费折扣。

进入实施所需输入是：带唯一 ID 的样地边界、候选事件或验证日期范围、账户可访问的月度系列与 Scenes 产品、批次配额。凭据在运行环境配置，不写进 CSV、请求档案或方案文档。当前阶段的成功标准是形成可追溯的采伐证据包，而不是完成整个 GRiTS 的生产数据立方体。

## 官方材料索引

以下资料于 2026-09-17 核对；实际账户权益、下载结果和文件头仍需首批真实数据验证。

- [P01：Mosaics 产品、原生投影和产品差异][P01]
- [P02：Orders Sources，Scenes 与 Basemaps 请求][P02]
- [P03：Orders Tools，Clip 参数与范围限制][P03]
- [P04：Orders Delivery，文件清单与来源数据][P04]
- [P05：Product Bundles，4/8 波段 SR 与质量资产][P05]
- [P06：PSScene 产品规范，June 2026，Ortho 产品][P06]
- [P07：Orders Mechanics，直接下载与刷新链接][P07]
- [P08：Usable Data Mask，历史覆盖与版本][P08]
- [P09：Pixel Provenance，合成图像的真实来源][P09]
- [P10：Data API Item Search，拍摄日期过滤与分页][P10]
- [P11：Basemaps Reference，series 时间查询与 mosaic 元数据][P11]

[P01]: https://docs.planet.com/data/imagery/basemaps/
[P02]: https://docs.planet.com/develop/apis/orders/sources/
[P03]: https://docs.planet.com/develop/apis/orders/tools/
[P04]: https://docs.planet.com/develop/apis/orders/delivery/
[P05]: https://docs.planet.com/develop/apis/orders/product_bundles/
[P06]: https://assets.planet.com/docs/Planet_PSScene_Imagery_Product_Spec_letter_screen.pdf
[P07]: https://docs.planet.com/develop/apis/orders/mechanics/
[P08]: https://docs.planet.com/data/imagery/udm/
[P09]: https://docs.planet.com/develop/apis/basemaps/pixprov/
[P10]: https://docs.planet.com/develop/apis/data/item-search/
[P11]: https://docs.planet.com/develop/apis/basemaps/reference/
