# PlanetScope 方案复审 v2：产品、API、CRS、下载单元与分析格网

> 当前阶段调整：有限样地论文验证按 [下载计划 v3](PlanetScope_plot_validation_download_plan_v3_20260917.md) 执行，先下载 polygon 裁剪 GeoTIFF 并保留交付 CRS。本文件保留作产品/API/CRS 技术参考；其中自建格网及 Zarr 设计暂缓。

核验日期：2026-09-17。依据：Planet 官方产品说明、API Reference、版本化技术规范，以及本地 S1/S2-GRiTS 源码与真实小型元数据。未使用账户凭据、提交订单或下载收费数据。

本报告补充并修订 [第一版方案](PlanetScope_GRiTS_design_20260917.md) 的产品范围和空间设计。第一版的去重、校验、账本及不可变产品提交机制保留；其 PSScene 获取方案不能代表全部 PlanetScope 产品。材料索引见文末。

## 1. 审查结论与必须修订之处

合理的统一方式是：**按产品选择发现/交付接口，保留各自原生空间与时间语义，共用校验、版本、目录和读取契约；需要融合时再定义共同分析网格。**

| 第一版不足 | 修订结论 | 影响 |
| --- | --- | --- |
| 主线仅覆盖 PSScene | 增加 Mosaics/Basemaps；ARPS 单独适配 | 不能将月度 basemap 放进 PSScene 检索 |
| 默认为 3 m UTM 派生 Zarr | PSScene、Basemap、ARPS 分别管理原生格网 | Basemap 常见原生为 EPSG:3857、约 4.77 m |
| 只给出 6 km 子块，未定义完整格网 | 补充 CRS 分区、固定原点、索引方向、仿射、边界归属及 hash | 同 CRS/分辨率并不保证像元重合 |
| 默认日 Zarr 套用范围过宽 | PSScene 可逐景/日择优；Mosaic 按 provider period；ARPS 按产品日 | 合成月份不能充当像元拍摄日期 |
| 单一来源索引 | 保留产品原生 provenance，内部允许一个编码关联多个 scenes | ARPS 同像元可能有多个来源 |
| 仅 Bucket 被强调为订阅落地路线 | 补充 Planet hosting → BYOC 原文件下载 | 不一定需要自备公有云桶 |
| grid hash 兼容性只看算法 | 必须核对 payload 和调用参数约定 | 现有 S1/S2 相同几何未必产生同一 ID |

第一版没有把 Basemap 错写为 3 m，但未覆盖该产品；若把其默认配置扩展至全部 PlanetScope，就会产生错误。以下推荐是设计选择，不能当作已有生产实现。

## 2. 产品类型与更新周期是两条独立维度

| 产品族 | 内容 | 时间意义 | 空间获取单元 |
| --- | --- | --- | --- |
| PSScene Ortho SR | 单景地表反射率，4b/8b 按产品与年代区分 | 实际 acquired timestamp | scene，或 scene 的 AOI 裁剪 |
| Visual Mosaics | 经视觉处理的拼接产品 | 一段合成期 | 官方 Quad |
| Normalized SR Mosaics | 用于分析的归一化 SR 拼接产品，有4b和8b | 一段合成期；各像元来源日期可不同 | 官方 Quad |
| 历史 NICFI / TFO 等系列 | 特定项目/合同与处理规范的 mosaics | 依系列而异 | Quad，需检查系列元数据 |
| Analysis-Ready PlanetScope | 经过几何/辐射等处理的4b分析就绪序列 | 近每日产品，并非单一scene | AOI裁剪或产品原生tile |

当前 Mosaics 官方页面与平台资料列有周、双周、月、季等周期；8b Normalized SR 也已列为产品。**未查到“所有账户均有标准年度 PlanetScope basemap”的通用承诺**。年度可能是定制/历史系列或用户自制合成；应以账户能访问的 series、interval 和实际时间范围判断。周期不同并不意味着要换一套 Basemaps API。[B01][B03][B05]

Visual、Normalized SR、PSScene SR、ARPS 的数值语义不同。影像有四个或八个光谱波段，也不代表处理相同。下载可能另带 Alpha 通道；不能把 Alpha 当作光谱波段或云掩膜。导入时依据产品字段、band roles 和实际 TIFF，而非仅根据 band count 推断。[B01]

NICFI 历史规范描述了不同的归一化参照与时间平滑处理，不能无条件当作普通 PSScene SR；TFO 权益也不能套用过去 NICFI 的免费使用假设。具体历史产品按其当期规范解释。[B08][B09]

## 3. API 的区别：发现、订购、订阅、原文件访问、按需处理

| API / 服务 | 核心职责 | 适用对象 | 不能混淆之处 |
| --- | --- | --- | --- |
| Data API | 检索 scene/item、查看资产；可激活并下载有权益的资产 | PSScene 等场景产品 | 不负责枚举月度 mosaic 系列；ARPS 不是 Data API scene 搜索产品 |
| Basemaps API | 枚举 series/mosaic、查找和下载 quads | 各周期 Mosaics | 月/季不是不同 API |
| Orders API | 批量订购、裁剪、部分处理及交付 | scenes、basemaps | 同一个 API，但两类 source 请求结构及可用工具不同 |
| Subscriptions API | 按查询/产品规则持续生成和交付 | PSScene catalog source、ARPS product source 等 | 不等于“每月 basemap 的唯一入口” |
| Tiles API | XYZ/WMTS 按需访问 | scene视觉瓦片、mosaic瓦片等 | 屏幕tile与下载Quad不同 |
| BYOC / Data Collections | 管理托管数据及读取原始文件 | 托管PSScene/ARPS等集合 | 原文件下载保留文件自身网格 |
| Processing API | 通过bbox/CRS/shape/evalscript输出影像 | 已有数据集合 | 导出TIFF由请求定义网格，是派生输出 |

上述接口分工由官方 API 索引和各产品入口交叉核对。[B02][B06][B11][B14][B15]

`api.planet.com` 下的 Data/Basemaps/Orders 等支持 Planet API key；Sentinel Hub 托管/处理接口采用 OAuth2，不能假定把同一个 API key 参数放到所有域名就有效。最终认证方法以账户及目标 endpoint 支持为准。[B16]

### 3.1 三条默认获取路线

```text
PSScene:
  Data搜索 → Orders(scenes) → HTTPS下载 / Bucket / hosting
  或 Subscriptions(catalog PSScene) → 交付适配器

Mosaics:
  Basemaps series → mosaic → intersecting quads → 直接COG下载
  或 Orders(source_type=basemaps) → 按AOI或quad_ids订购

ARPS:
  Subscriptions(source=PS_ARD_SR_DAILY) → Bucket
  或 Subscriptions → Planet hosting → BYOC原文件下载
```

PSScene 不需要裁剪/处理时，可评估直接 Data asset 激活下载；需要冻结 AOI 裁剪、bundle 与交付清单时，仍采用第一版的 Orders 主线。此选择不改变数据物理产品。

ARPS source ID及hosting请求结构依据官方Subscriptions示例。[B18]

### 3.2 Basemaps 端点与身份

基址为 `https://api.planet.com/basemaps/v1`：

```text
GET /series/
GET /series/{series_id}/mosaics/
GET /mosaics/{mosaic_id}/
GET /mosaics/{mosaic_id}/grid/
GET /mosaics/{mosaic_id}/quads/?bbox=west,south,east,north
GET /mosaics/{mosaic_id}/quads/{quad_id}/
GET /mosaics/{mosaic_id}/quads/{quad_id}/items/
```

注意 bbox 单位是经纬度。Basemaps Overview 的一个 series 示例路径与 Reference 不一致；本报告采用 Reference，并建议客户端优先跟随响应 `_links` 及分页链接。[B02][B04]

Orders 请求 mosaic 时用 `source_type="basemaps"` 和 `mosaic_name`，另给 geometry 或 quad_ids。Basemaps 查询使用 mosaic_id，两者不能混填。按 geometry 订购是选择相交 quads；要裁剪，需另用 clip。mosaic 的 clip 支持 geometry 路线，不应给 quad_ids 路线套同样请求。[B06][B07]

### 3.3 Tiles 并非一律只能看图

默认 XYZ 为 EPSG:3857、256² PNG，但当前官方也支持全位深 GeoTIFF/NumpyTiles，可用 `proc=off` 与对应 format。数值窗口访问可用；长期档案仍优先整套 Quad COG、QA、provenance。高于产品原生 zoom 的结果可能只是过采样，不能据此宣称获得更高空间细节。[B05]

## 4. 直接下载究竟是什么 CRS？

**CRS 是坐标参考系统；WGS84 基准、投影方式和 EPSG 编号需要一起理解。GeoJSON 用经纬度，不表示返回的栅格也用经纬度。**

| 直接获取的对象 | 常见/规定的原生 CRS | 像元与尺寸 | 备注 |
| --- | --- | --- | --- |
| PSScene Basic | 未投影到制图格网、未正射 | 传感器产品几何 | 需要RPC/正射处理；本项目不作为默认 |
| PSScene Ortho / Ortho SR | WGS84 / UTM | 3 m；景尺寸与范围变化 | 读取每个文件的实际UTM带及南北半球 |
| 标准PlanetScope Mosaic Quad | WGS84 / Web Mercator，EPSG:3857 | 常见L15约4.77 m；4096² | 以实际mosaic grid/TIFF为准 |
| ARPS v1.1 | WGS84 / UTM | 3 m；大AOI tiled delivery为8000²、24 km | 小AOI为裁剪输出，不一定完整24 km |
| XYZ Mosaic Tile | EPSG:3857 | 256²；随zoom变化 | 不等同4096² Quad |
| Orders reproject 输出 | 请求指定的CRS | 请求分辨率及工具输出尺寸 | 已经是重投影结果 |
| Processing API 导出 | bounds中声明的CRS | bbox和输出shape/resolution定义 | 不代表供应商原始网格 |

PSScene 对照 June 2026 产品规范的 Basic/Ortho 表；ARPS 对照版本化 v1.1，避免引用旧的无版本页面。[B10][B11] Mosaic/XYZ 来源见 [B01][B05]。

PSScene 北半球 UTM 通常表示为 EPSG:326xx，南半球为 EPSG:327xx，xx 是带号。公开资料没有给出可依赖的“跨带/跨赤道 scene 必定按中心点定 CRS”算法；不要自行当作供应商契约。**权威值来自交付 GeoTIFF 的 CRS/transform，以及 XML/STAC 投影元数据。**[B10][B17]

厄瓜多尔不能全国写死 EPSG:32717：其大陆跨赤道，也不局限于一个UTM带。本地真实S1 store 已同时出现 EPSG:32717 和 EPSG:32617；AOI与参考格网确定前，只能给条件化的目标CRS。

L15 Web Mercator 的标准投影像元宽度可由 `2π×6378137 / (256×2^15)` 算得约 **4.7773142678 m**，4096像元约 **19,567.879 m**。这是投影坐标长度，地面像元近似再乘 `cos(latitude)`；不适合把3857平面面积直接作为合同面积或林地面积。[B01][B05] 入库不要用这里的近似数字覆盖TIFF真实transform。

下载端必须登记：`source_crs_wkt/epsg`、`source_transform`、`source_width/height`、`source_pixel_size`、`source_bounds`；分析端另登记对应 `target_*`。不能用一个 crs 字段同时覆盖两种空间身份。

## 5. 四种空间单元必须分开

| 单元 | 功能 | 举例 |
| --- | --- | --- |
| 供应商产品单元 | 稳定识别与重用交付内容 | scene、mosaic quad、ARPS tile |
| 获取AOI/订单批次 | 控制请求范围、权限、成本与网络任务 | 一组相邻样地的并集+明确buffer |
| 本地分析tile | 固定空间支持，供Zarr组织与并行计算 | 7.68 km的PS派生tile |
| Zarr chunk/shard | 压缩、读窗、文件/对象数量与写入效率 | `(1,512,512)` |

不能因为分析网格有100个tile，就把一个横跨这些tile的scene订购100次。也不能把官方4096² Quad误当成Zarr必须使用4096² chunk。

**PSScene 下载切片**：按相邻AOI群集生成 acquisition units，使用合法的并集或分离Polygon任务，去除交叠请求；按 scene/资产版本/clip recipe 去重。一个下载件可供多个本地tile读取。下载几何保留配准及插值buffer，其大小必须进入预算；远隔样地不使用巨大矩形包围框无条件扩单。

**Basemap 下载切片**：优先查询并沿用官方相交quads；稀疏小AOI比较整quad与Orders geometry+clip的实际成本。按bbox查询后做准确AOI相交检查。相同quad跨月份可作为时序存储单元，但仍验证每期CRS、transform和尺寸。

**ARPS 下载切片**：先遵守该产品的Polygon/AOI和交付约束。保留原生tile或稳定裁剪窗口；需要小块处理时按原生像元整数窗口分块，不为迁就本地默认tile而立即重投影。[B11][B12]

## 6. 自建PSScene分析格网：完整、可执行的定义

### 6.1 推荐尺度及适用边界

第一版6 km不是错误，但它只给了尺度。对**新建PSScene派生3 m网格**，建议试点采用7.68 km：

| 边长 | 3 m像元数 | 每边512 chunk数 | 每边30 m像元数 | 8b uint16单日光谱量 |
| --- | ---: | ---: | ---: | ---: |
| 6,000 m | 2000 | 4，末块464像元 | 200 | 64 MB |
| **7,680 m** | **2560** | **5** | **256** | **104.86 MB** |
| 15,360 m | 5120 | 10 | 512 | 419.43 MB |

这是工程分块取舍；不改变3 m像元的科学含义。7.68 km不必然比6 km更省总存储，小AOI占用比例、读窗模式与失败重建成本都要试点。现有已冻结的6 km数据不应仅为整除chunk而迁移。该表不用于重新切割官方Basemap/ARPS事实层。

### 6.2 格网公式

每个CRS分区固定格网原点 `(X0,Y0)`，x向东、y向北，边长 `L=7680`、像元 `p=3`、尺寸 `N=2560`。tile列号c向东增，tile行号r向北增；栅格内部行i向南增。

```text
c = floor((X - X0) / L)
r = floor((Y - Y0) / L)
xmin = X0 + c * L
ymin = Y0 + r * L
xmax = xmin + L
ymax = ymin + L

Affine(a,b,c,d,e,f) = (3, 0, xmin, 0, -3, ymax)
GDAL GeoTransform  = (xmin, 3, 0, ymax, 0, -3)

x[j] = xmin + (j + 0.5) * 3
y[i] = ymax - (i + 0.5) * 3
width = height = 2560
```

两个六参数格式的顺序不同，必须注明，不能互换。tile边界归属使用半开区间 `[xmin,xmax) × [ymin,ymax)`；任何边界像元只归属一个分析tile。读取buffer可重叠，正式统计的core/ownership mask不可重复。

`tile_id` 建议包含 grid_version、EPSG、带符号c/r，例如 `psg1_EPSG32717_C70_R1292`；不命名成Planet官方tile。MGRS只保留为多对多关联字段，不能让不同MGRS父块各建一套重叠PS tile。

### 6.3 原点与S1对齐

固定原点不能逐次由当前AOI bbox或首景左上角决定，否则增加AOI/换scene会让全库漂移。

有既有S1 30 m参考时，先核查其实际CRS、轴方向与origin phase。若参考为标准north-up且：

```text
(S1_x_origin - X0) / 30 是整数
(S1_y_origin - Y0) / 30 是整数
```

则3 m格网与其边界嵌套，每个30 m像元对应10×10个3 m像元。该关系仍不证明跨传感器地物已配准。若不同S1 store的phase不同，必须选定主参考或分grid family；不能逐tile追随不同原点。

无参考时可按每个UTM CRS固定 `(0,0)` 原点；有参考时，只有通过上述整数相位检查才采用该原点。不同半球有不同假北距，不能声称南北两个0-origin格网在赤道无缝嵌套。跨带、跨半球设唯一空间归属，融合时用明确目标CRS和warp；不修改已有store的CRS标签以求一致。

### 6.4 来自本地S1元数据的具体例子

已核查的17MPU参考样例为 `EPSG:32717`、Affine `[30,0,540960,0,-30,9929580]`。两个origin均与0-origin相差30 m整数倍，因此上述零原点格网与这个参考样例边界嵌套；全带推广前仍需检查其他目标参考。

参考左上角所在的tile为c=70、r=1292，具体网格：

```yaml
grid_version: psg1
crs: EPSG:32717
tile_id: psg1_EPSG32717_C70_R1292
lattice_origin: [0, 0]
bounds_xy: [537600, 9922560, 545280, 9930240]
transform_affine: [3, 0, 537600, 0, -3, 9930240]
width: 2560
height: 2560
pixel_is_area: true
chunk_shape: [1, 512, 512]
```

这是几何定义例子，不是已生成的格网文件或用户AOI范围。17MPU参考覆盖多个这种tile；也不能把参考store外包框等同一个标准100 km MGRS方块。另有17NPA真实参考使用EPSG:32617。

本地证据根为 `D:/QGIS/s1grits-dataset/Ecuador_Datasets/S1-GRiTS_Ecuador_40tiles_201601_202606_v3/`，仅读取各store的 `zarr.json`，未读取大型像元数组：

| tile/产品 | CRS | Affine | width×height |
| --- | --- | --- | --- |
| 17MPU / smonthly_ASCENDING / TK18 | EPSG:32717 | `[30,0,540960,0,-30,9929580]` | 6913×5720 |
| 17MPV / smonthly_ASCENDING / TK18 | EPSG:32717 | `[30,0,521730,0,-30,10025730]` | 9083×5688 |
| 17NPA / smonthly_ASCENDING / TK18-19 | EPSG:32617 | `[30,0,517860,0,-30,131880]` | 8770×5719 |

17MPU文件相对路径为 `17MPU/smonthly_ASCENDING/zarr/s1grits_smonthly_17MPU_ASCENDING_TK18.zarr/zarr.json`。17MPV的南半球CRS外包框已越过赤道，进一步说明store支撑范围与唯一生产归属不可混用。以上三个样例不代表全部历史store的相位均已验证。

### 6.5 服务端还是本地切片

Orders `reproject` 公开参数包括 projection/resolution/kernel，没有完整目标origin/affine参数，故仅写EPSG+3 m不足以证明严格对齐。scene的 `tile` 工具有 origin_x/origin_y/pixel_size/tile_size，可与reproject结合定义服务端tile；mosaic订单不支持同一套tile工具。[B07]

默认科研归档路线仍是“保留交付Ortho文件 → 本地按明确transform一次warp”。若选择服务器reproject+tile，则记录完整请求，并检查交付结果确实符合上述网格；不要假定其内部仅发生一次插值。

## 7. 不同产品如何组织Zarr

```text
Planet-GRiTS/
  raw/psscene/{item_id}/{delivery_revision}/...
  raw/mosaics/{series_id}/{mosaic_id}/{quad_id}/{revision}/...
  raw/arps/{subscription_id}/{provider_tile_or_grid_id}/{date}/{revision}/...
  cubes/psscene_sr_3m/{grid_family}/{tile_id}/{variant}/{partition}/{revision}/...
  cubes/mosaics_native/{series_id}/{native_grid_id}/{quad_id}/{partition}/{revision}/...
  cubes/arps_native/{product_version}/{native_grid_id}/{partition}/{revision}/...
  derived/fusion_30m/{reference_grid_id}/{recipe}/{revision}/...
  catalog.parquet
```

这是逻辑布局；实际AOI掩膜产品仍须按第一版将analysis_aoi_hash纳入身份或路径，防止不同AOI互相覆盖。公开产品、任务和事实资产根应分别配置，不以命名相似推定可合并。

- **PSScene**：raw逐景长期保留；逐景分析用obs维度及真实acquired坐标；需要唯一日轴时另做有来源的日择优。3 m分析Zarr明确标为aligned/derived。
- **Mosaic**：以series、quad和真实网格为组，可建立原生3857时序Zarr，避免入库即重采样。每个时间位置代表provider composite period，保存time_bounds与mosaic_id。同quad但网格变更时分新组。
- **ARPS**：优先复用原生格网。稳定AOI裁剪文件经验证后可直接堆叠；范围改变则按固定原生整数窗口重排，或分组，不能直接append异形数组。
- **融合**：按目标任务投影到S1 30 m或其他明确网格。Basemap可直接3857→30 m，避免先升采样到3 m再降采样。SR按有效支持聚合，输出valid_fraction；分类与provenance使用各自明确规则。

无需为所有文件同时生成原生Zarr和派生Zarr。先保留COG事实档案；确有重复时序读取需求的区域/产品再物化Zarr。

Basemap从约4.77 m改采样到3 m仍是同一来源信息，不成为3 m原生产品。若为了对比而生成3 m格网，必须保留source_resolution与resampling_method。

## 8. 不能统一掉的元数据与时间语义

公共核心：product_family、provider、source_identity/revision、asset checksums、source/target grid、physical_quantity、units、band roles、processing signature、时间语义、覆盖/质量与提交状态。

| 产品 | 必须补充的专属字段 |
| --- | --- |
| PSScene | item_id、asset_type/bundle、instrument、acquired/published/updated、publishing_stage、source/clip footprint、UDM_version |
| Mosaic | series_id/name、mosaic_id/name、provider interval、product_type、normalization target/version、quad_id、grid metadata、composite start/end、source-acquired range、sourcetrace状态 |
| ARPS | source ID、subscription_id、provider tile/grid、product/pipeline version、backfill/forwardfill、SR/QA/STAC paths、原生QA schema、source-code映射 |

不要将三者都命名成一个含义模糊的 `monthly_sr`。`cadence=monthly` 与 `temporal_semantics=composite_interval` 分别记录；来源时间未知就标unknown。

**ARPS的重要修订**：原生QA不是UDM2；其provenance整数可对应多个scene IDs。因此保留供应商编码与原始元数据，并在内部采用 `source_set_id → scene/revision列表`，不凭空填贡献权重。[B11]

对mosaic/ARPS进行双线性重投影时，目标像元可能混合多个原生像元甚至多个来源。最近邻搬运的provenance标签只能标为代表性来源，不能宣称完整精确贡献；若要精确解释，保存采样支持或返回原生像元核查。PSScene按每景warp再做同源择优可保持其scene级来源规则。

光谱编码也不能统一假设uint16：ARPS原生SR/QA有其signed integer/nodata规范；Visual、Alpha、UDM与provenance分别定义。沿用第一版CF解码测试原则，但不能把PSScene的dtype、0填充值或UDM策略强加给其他产品。

## 9. 对当前巴沙木采伐历史研究的产品取舍

这是根据“月尺度定位、重复事件辨识”的研究目标作出的设计判断，不是Planet产品的性能保证。

| 用途 | 首选证据 | 使用限制 |
| --- | --- | --- |
| 采伐边界/景观浏览 | Visual或SR月度mosaic | 适合解释空间状态，需查来源时间 |
| 采伐日期区间 | 原始PSScene清晰观测；或带来源的ARPS | 保存最后完整冠层/首次移除的真实观测日期 |
| 稳定植被时间序列 | ARPS或经过验证的PSScene SR处理 | 产品权益、质量与处理版本分别验证 |
| 年度/季度面积概览 | 相应mosaic或自制合成 | 不能默认支持月尺度事件定年 |

官方Pixel Provenance明确说明，较长合成期可能混合变化前后地表状态，甚至不完整表现连片事件。[B13] 例如某月20日采伐，而月度产品在该像元选用了2日晴空景，该月mosaic仍可能显示完整冠层。月末/月中标签都不能替代2日这个实际观测。

因此可先用月度Basemap定位和筛查，再针对事件窗口订购有权益的Scenes；这一模式比默认下载全部每日Scenes更适合“有限样地历史核验”，但必须先确认mosaic来源与scene访问权益。长期自动监测则采用Scenes/ARPS主线。

Basemap和Scene若来自同一批观测，不能当作两份完全独立的验证证据。归一化或多时相处理对突变的影响应通过事件样例核查。

## 10. 对S1/S2兼容性的进一步发现

本地S1/S2的 `make_grid_id` 算法相近，但tile label和可选resolution参数也参与hash。S1部分调用不传resolution，S2传入二维resolution，即使实际几何一致也可能有不同ID。**保留既有ID，不重写历史文件；新PS schema显式声明grid_id_version与完整payload。**

读取器的精确网格判断应核对标准化CRS、完整transform、shape、坐标轴，并区分“同一完整格网”和“同一像元晶格的不同窗口”。不同window本来就应有不同grid_id，可另记录共同 `grid_family_id`。不要仅凭hash不同就推断必须插值，也不要因同CRS就直接拼接。

S2的MGRS枚举读取了shapefile geometry，但当前helper未显式处理 `.prj`/CRS转换。Planet AOI准备必须读取源CRS后显式转换为经纬度，固定lon/lat顺序；不能复用该helper后假定任何输入shapefile都正确。[本地：`../../S2-GRiTS/src/s2grits/grid.py`]

## 11. 修订后的落地顺序与验收

1. 取得权限后只读枚举scene资产、可访问mosaic series及interval、ARPS权益；冻结 `product_profile`。一个API key不意味着拥有所有产品。
2. 选择一个实际AOI，分别检查一个PSScene Ortho SR、一个目标Basemap Quad；只有已获ARPS权益时增加ARPS样例。检查真实CRS、transform、band roles、QA、provenance与时间。
3. 如果任务是论文事件核验，先走“月度mosaic筛查 + 有针对性的Scenes”；若是长期像元监测，再比较Scenes与ARPS成本/可用性。
4. PSScene派生网格生成前冻结zone/hemisphere、原点、tile尺寸及ownership规则；Basemap/ARPS保留各自原生grid。用实际S1参考做相位检查。
5. 在两相邻tile、跨带/赤道附近样例上验证无重叠计数/无缝隙；检查其面积和像元覆盖，不能只检查EPSG。
6. 验证同一个scene/quad被多个AOI引用时不会重复订购；同一来源不同版本不会重复计数或覆盖错误变体。
7. 验证mosaic来源日期、ARPS一对多provenance、QA=0/负nodata、Alpha、CF缩放及重采样均正确。
8. 保留第一版的断点恢复、manifest/hash、迟到/修订、catalog发布和真实读窗验收。

本次完成公开规格和本地契约审查，未验证账号实际series清单、年度产品权益、真实Planet文件头及运行吞吐。这些是后续账户试点需要补齐的证据，不影响本报告对产品/API/CRS类别的区分。

## 12. 官方材料索引

以下资料于2026-09-17在线核对。网页和搜索摘要存在更新不同步时，以版本化规范/API Reference与实际文件为准。

| 索引 | 官方材料 | 核查用途与边界 |
| --- | --- | --- |
| B01 | [Mosaics产品](https://docs.planet.com/data/imagery/basemaps/) | Visual/4b/8b normalized SR、Quad规格、周期；不证明账户覆盖 |
| B02 | [Basemaps API](https://docs.planet.com/develop/apis/basemaps/) | series/mosaic/quad层次及直接下载 |
| B03 | [Work with Mosaics](https://docs.planet.com/platform/get-started/access-data/work-with-mosaics/) | 平台系列和周期；不将所有UI选项当普遍权益 |
| B04 | [Basemaps Reference](https://docs.planet.com/develop/apis/basemaps/reference/) | 端点、grid、quad查询与source items |
| B05 | [XYZ Tile Services](https://docs.planet.com/develop/apis/tiles/xyz/) | 256²、3857、数值输出、过采样、双周例子 |
| B06 | [Orders Sources](https://docs.planet.com/develop/apis/orders/sources/) | scenes/basemaps共用Orders但请求不同 |
| B07 | [Orders Tools](https://docs.planet.com/develop/apis/orders/tools/) | clip/reproject/tile能力和产品适用限制 |
| B08 | [NICFI规范补充PDF](https://assets.planet.com/docs/NICFI_Basemap_Spec_Addendum.pdf) | 历史产品处理语义；不能推广到全部mosaics |
| B09 | [Tropical Forest Observatory](https://www.planet.com/tropical-forest-observatory/) | 当前项目及历史档案入口；权益需账户确认 |
| B10 | [PSScene规范PDF，June 2026](https://assets.planet.com/docs/Planet_PSScene_Imagery_Product_Spec_letter_screen.pdf) | Basic/Ortho、3m、WGS84/UTM、投影元数据 |
| B11 | [ARPS规范v1.1.0，April 2026](https://docs.planet.com/data/imagery/arps/techspec/v1-1-0/) | 原生格网、三文件、QA与多来源映射 |
| B12 | [Subscriptions Sources](https://docs.planet.com/develop/apis/subscriptions/sources/) | catalog与ARPS source区别 |
| B13 | [Pixel Provenance](https://docs.planet.com/develop/apis/basemaps/pixprov/) | 合成期与像元采集日期、变化解释 |
| B14 | [BYOC Reference](https://docs.planet.com/develop/apis/byoc/reference/) | 托管集合tiles/files及Range下载 |
| B15 | [Processing API](https://docs.planet.com/develop/apis/processing/) | 自定义CRS输出；不是原文件下载 |
| B16 | [Authentication](https://docs.planet.com/develop/authentication/) | API key与OAuth2/域名差异 |
| B17 | [PROJ UTM](https://proj.org/en/stable/operations/projections/utm.html) | 自建UTM分区的一般原理；不代表Planet内部选带算法 |
| B18 | [Subscriptions Mechanics](https://docs.planet.com/develop/apis/subscriptions/mechanics/) | ARPS source ID与hosting请求示例 |

[B01]: https://docs.planet.com/data/imagery/basemaps/
[B02]: https://docs.planet.com/develop/apis/basemaps/
[B03]: https://docs.planet.com/platform/get-started/access-data/work-with-mosaics/
[B04]: https://docs.planet.com/develop/apis/basemaps/reference/
[B05]: https://docs.planet.com/develop/apis/tiles/xyz/
[B06]: https://docs.planet.com/develop/apis/orders/sources/
[B07]: https://docs.planet.com/develop/apis/orders/tools/
[B08]: https://assets.planet.com/docs/NICFI_Basemap_Spec_Addendum.pdf
[B09]: https://www.planet.com/tropical-forest-observatory/
[B10]: https://assets.planet.com/docs/Planet_PSScene_Imagery_Product_Spec_letter_screen.pdf
[B11]: https://docs.planet.com/data/imagery/arps/techspec/v1-1-0/
[B12]: https://docs.planet.com/develop/apis/subscriptions/sources/
[B13]: https://docs.planet.com/develop/apis/basemaps/pixprov/
[B14]: https://docs.planet.com/develop/apis/byoc/reference/
[B15]: https://docs.planet.com/develop/apis/processing/
[B16]: https://docs.planet.com/develop/authentication/
[B17]: https://proj.org/en/stable/operations/projections/utm.html
[B18]: https://docs.planet.com/develop/apis/subscriptions/mechanics/
