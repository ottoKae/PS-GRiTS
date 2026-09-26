# Scenes 格网方案的开源证据与下游分析评审

日期：2026-09-26。审查对象：[Scenes 格网时序设计](scenes_gridded_zarr_design.md)。本轮完成开源项目文档、标准和原始论文检索、源码对照及可复现的分块/投影计算；**没有完成真实 Scene cube 的性能或分类精度验收**。文中推荐属于结合这些证据作出的工程判断，开源项目的成绩不等于本仓库的成绩。

## 1. 评审结论

**方向可行，建议有条件通过设计评审。** 固定区域 UTM 3 m、独立 Quad 对齐产品、原件保留、逐观测不可变提交，与成熟数据立方体实践一致。原方案主要解决正确入库与复现；若目标包含快速像元调用、分类和面积估算，还必须补足查询布局、模型输入和面积统计合同。

| 原方案设计 | 评审 | 必要限定或修订 |
| --- | --- | --- |
| 固定 UTM 3 m 主格网 | 保留 | 区域分析合理；3 m 是采样间距，不等于全球原始 GSD 相同或严格等积 |
| 与指定 Basemap Quad 对齐 | 保留为独立派生产品 | 复制完整 geobox；Quad ID 仅作索引时没有像元对齐含义 |
| 全球多个投影分区 | 保留 | 明确唯一统计归属、跨区 patch 和极区范围，控制重复存储 |
| 一个 observation×tile 一个 Zarr | 保留为可靠入库层 | 不能直接宣称它是最优的长时序查询布局 |
| 2048 tile、512 chunk | 改为基准候选 | tile、storage chunk、计算块、模型 patch 是四个不同概念 |
| nearest 首期基线 | 保留 | 易审计；不承诺分类/指数/缩采样精度总是最好 |
| masks、同日多景、修订和快照 | 保留并加强 | 外部 loader 默认融合、Xarray 自动 scale/fill 都需防护 |
| 面积用像元统计 | 必须扩展 | 分数覆盖、地面面积、未知面积和独立样本误差校正 |
| 写入正确即下游可用 | 不成立 | 另验配准、模型泛化、读取性能与面积误差 |

报告末尾列出 **34 组一手资料**。覆盖开源工具、机构运行产品、格式标准和作者论文；没有用论坛观点替代技术依据。

## 2. 开源实践是否支持固定格网

[ODC GridSpec](https://odc-geo.readthedocs.io/en/latest/_api/odc.geo.gridspec.GridSpec.html) 将 CRS、tile 大小、分辨率和原点共同作为格网定义；[ODC-STAC](https://odc-stac.readthedocs.io/en/latest/_api/odc.stac.load.html) 可用 GeoBox 指定精确输出格网。[gdalcubes](https://gdalcubes.github.io/source/reference/ref/cube_view.html) 则显式区分影像集合、目标 cube、空间重采样和时间聚合。它们说明 Scene 原本没有统一边界并非障碍，也说明格网和时间合成应由显式规则决定。

[HLS](https://hls.gsfc.nasa.gov/products-description/tiling-system/) 在全球采用 UTM/MGRS 分区；[DEA](https://knowledge.dea.ga.gov.au/guides/reference/collection_3_summary_grid/) 对单次观测与区域统计产品采用不同格网。这支持“区域精细分析＋跨区统一目录＋必要时另建等积统计产品”，而非强制全世界只有一个投影数组。

反例同样需要吸收：[Wasting petabytes](https://repositum.tuwien.at/bitstream/20.500.12708/187762/1/Bauer-Marschallinger-2023-ISPRS%20Journal%20of%20Photogrammetry%20and%20Remote%20Sensing-vor.pdf) 指出 Sentinel-2 的特定 UTM/MGRS 格网会带来显著重叠，论文测得全球陆地覆盖冗余约 33%。该数值不能套作本项目预测；它要求我们设计唯一统计区域和有界 halo，而不是照搬所有重叠 tile。

**判断：UTM 是当前研究区域的合理默认，不是全球一切任务的最优投影。** 若主要任务转为跨国/大陆面积汇总，应根据研究范围选择适当等积格网，或直接对各分区做椭球面积加权后汇总，不必为统计再复制全部 3 m 影像。

### 2.1 四种“网格”不要混淆

| 概念 | 例子 | 解决的问题 |
| --- | --- | --- |
| 地理索引 | Quad、H3、bbox | 找到候选数据、区域分组 |
| 像元格网 | 固定 CRS＋affine＋shape | 每个像元实际位于何处 |
| 存储分块 | Zarr `(t,y,x)` chunk/shard | 一次读取、解压与写入多少数据 |
| 分析支持范围 | 模型 patch、地块、等积统计单元 | 模型邻域、标签和统计量代表什么 |

[H3](https://h3geo.org/docs/core-library/restable/) 同一级单元并非严格等面积，且父子单元的[几何包含关系是近似的](https://h3geo.org/docs/highlights/indexing/)。首期不建议把原始多波段矩形影像全面变为六边形数组。H3 可作为目录/结果聚合索引，精确相交和面积仍须用真实几何。

## 3. 最容易忽略的正确性：共同格网不等于共同观测位置

HLS 官方给出一个具体例子：相同 UTM 区、同为 30 m 的 Landsat 与 MGRS，因为原点位于像元中心/角点不同，仍有 15 m 相位差；其处理还包括 QA、辐射和波段响应调整。[HLS 算法](https://hls.gsfc.nasa.gov/algorithms/)

因此本项目需要三个独立验收层：

1. **格网合同**：像元边界、中心、CRS、axis order、affine、shape 一致，不能只检查 EPSG 和分辨率。
2. **残余配准**：稳定地物在多期影像中仍落在相同位置。保存参考景、局部控制窗口、位移中位数/P95、可靠性和排除原因；阈值由小地块、分类、变化检测的实际容差决定。
3. **辐射可比性**：传感器代际、观测角、阴影、地形和处理版本差异须评估；统一格网不消除它们。

[AROSICS 原论文](https://gfzpublic.gfz-potsdam.de/rest/items/item_2344888_3/component/file_2344895/content) 给出了开源局部配准实践；[CubeSat 分析就绪研究](https://gfzpublic.gfz-potsdam.de/pubman/item/item_5007600_1/component/file_5007797/5007600.pdf) 将质量、共配准和辐射归一化分开处理。首期可只执行位移诊断/筛选；如修正位移，应合并几何变换后尽量一次重采样，并形成新的处理产品。

nearest 可以作为来源值可追溯的首期基线。缩采样到较粗 Quad 时还应比较有效面积加权；连续反射率的 bilinear 必须处理污染样本、共同光谱支持和输出 dtype。QA 原始 bitfield 只能按合法离散规则处理，输出粗尺度的 cloud fraction 或保守云标志是另一种聚合产品，不能把位字段求均值。**nearest 保留抽到的 DN，不代表在所有下游任务上误差最小。**

## 4. 像元快速读取：原分块需要任务化设计

### 4.1 确定性的解码成本示例

假定每个波段一个数组、128 个观测、8 波段 uint16，读取一个点的全部时序；所有所需块存在，冷缓存，按完整 chunk 解码，不计 QA、压缩和元数据。返回科学值只有 `128×8×2=2048 bytes`。

| 每波段 chunk `(t,y,x)` | 所需逻辑块数 | 解码科学数组体积 | 返回数据 |
| --- | ---: | ---: | ---: |
| `(1,512,512)`，原初值 | 1024 | 512 MiB | 2 KiB |
| `(8,64,64)`，候选查询视图 | 128 | 8 MiB | 2 KiB |
| `(16,64,64)`，候选查询视图 | 64 | 8 MiB | 2 KiB |
| `(16,32,32)`，候选查询视图 | 64 | 2 MiB | 2 KiB |

这不是实际网络字节、峰值内存、耗时或加速倍数。科学值/QA 分组、压缩、部分解码实现、缓存和请求合并会改变成本；完整性校验策略也影响读取量。本计算只证明大空间块对孤立点请求存在读放大。[复现脚本](../tooling/review_scene_grid_math.py)、[本次计算输出](evidence/scene_grid_review_calculations_20260926.json)。运行：`.\.venv\Scripts\python.exe tooling\review_scene_grid_math.py`。

时间 chunk 从 8 变为 16 减少块数，但在此例中不减少解码总量；空间 chunk 从 64 变为 32 才进一步减少点查询解码量。反过来，整 tile 分类可能更适合较大空间块。不能从这张表就选出全任务最优参数。[Zarr 性能文档](https://zarr.readthedocs.io/en/stable/user-guide/performance/)

### 4.2 建议的最小三层结构

```mermaid
flowchart TD
    A[原始 Ortho TIFF 与 UDM2<br/>固定来源快照] --> B[统一格网的不可变观测分段<br/>可靠入库与复现]
    B --> C[按索引和窗口读取<br/>批量点查询与 patch]
    B --> D[按实测需要生成查询视图<br/>时间重分块或固定点特征表]
    D --> C
    C --> E[分类概率与类别图<br/>模型和质量版本]
    C --> F[地块指数及有效面积统计]
    E --> G[面积积分与独立样本误差校正]
```

第一层保留原件；第二层沿用已有设计的不可变 observation×tile Zarr；第三层首先只是薄查询接口，只有实测需要时才物化优化视图。这样不把全部归档再复制一遍，也不会用查询优化破坏原始观测。

对于固定样地/固定点的高频查询，输出版本化的点时序/特征 Parquet 往往比反复随机读取影像更直接。不能把全球每一个像元的每个日期全部展开为 Parquet 行，行数和元数据会迅速增长。任意新点仍从格网 cube 读取。

对于大量任意点的长时序，可测试 8–32 个观测一段的不可变重排视图及 32/64/128 空间 chunk。每个视图冻结有序 slice 集合和 `slot→observation_id` 映射；只是布局变化时保留科学处理身份，另有 `layout_id/view_id`。加入旧日期或来源修订时发布新视图，不改写旧快照，也不把一天折叠成一个观测。

纯布局重排必须保持数值、单位、有效性和来源不变，不顺便缩放或插值；新增科学运算则另有处理产品身份。

Zarr v3 sharding 可以将多个小 chunk 放入较少存储对象，但不会自动修复过大的读取 chunk；需要分别选读取粒度和写入粒度。[Sharding 规范](https://zarr-specs.readthedocs.io/en/latest/v3/codecs/sharding-indexed/index.html) Dask 计算块又是另一层，通常应为存储块的整数倍；不要把“Dask 建议较大计算块”直接当成点查询的磁盘布局。[Dask chunks](https://docs.dask.org/en/stable/array-chunks.html)

### 4.3 读取接口必须先筛选，再开数组

拟议操作均返回完整来源和有效性，不只是裸 values：

| 操作 | 关键行为 |
| --- | --- |
| `sample_points(points, crs, observations, bands)` | 变换坐标后定位确定像元；按 tile/chunk 合并点，批量读取一次再还原请求顺序 |
| `read_window(grid, window, observations, bands)` | 只读必要窗口；限制输出字节数；空范围和缺测有明确状态 |
| `iter_patches(..., patch, halo)` | 同一目标格网读取相邻 tile 的上下文；返回中心有效区域，避免重复写出 |
| `zonal_stats(polygons, ..., area_method)` | 返回统计值、完整目标域、有效/未知面积、采样支持和质量策略 |

默认点取值应明确定义为“所在目标像元”，并返回 `(grid_family_id,target_grid_id,row,col)`、中心坐标和实际采集时间。点间插值是单独模式，不能静默改变科学值。跨 CRS 的 patch 不能直接拼接矩阵，需另选目标格网或返回分区结果。

当前 `scene_reader._read_rows()` 全表转 Python list 的方式适合小规模原件索引，不适合大目录的交互查询。新增读取层应使用 `pyarrow.dataset` 的列裁剪和 filter，按产品/格网/tile/UTC 范围选择；在表中保持可过滤的类型化字段，而非全部塞进 JSON。[Arrow Dataset](https://arrow.apache.org/docs/python/dataset.html)

完整性校验与查询成本需要协调：固定 generation 的读取会话首次验证 manifest、索引表与引用关系，在受控不可变/只读条件下复用验证结果；刷新 generation、迁移或检测异常时复验。若来源可被任意修改，不能无条件信任缓存。不要每次点查询重新扫描全部 Parquet 求整表 SHA；请求涉及的像元 chunks 仍按原完整性合同校验。基准分别记录首次校验成本和会话内查询成本。

目录规模增长后，再按产品/投影区/时间粗分区，按 tile/time 排序并配置适当 row groups；不能每个像元或每个小 tile 一个微小 Parquet 文件。可由固定格网公式定位 tile，任意 footprint 用 bbox 先筛选、真实相交后确认。若导出 geometry，应遵守明确版本的 [GeoParquet](https://geoparquet.org/releases/v1.1.0/)；普通 Parquet 加四列 bbox 不自动成为 GeoParquet，也不自动具有空间树索引。

### 4.4 必须与 TIFF/COG 进行公平比较

分块 TIFF 本身支持窗口读取；符合 [OGC COG](https://docs.ogc.org/is/21-026/21-026.html) 的文件还可通过范围请求和概览支持云端读取。不能假定所有 Planet 原件都是同一种 COG 布局，应检查实际文件。低频、小窗口查询可能无需额外持久化整套 Zarr。

开源 [GeoTIFF→GPU 研究](https://arxiv.org/abs/2506.06235) 表明块对齐和读取器设置会显著改变吞吐；其特定实验提升不能转用为本项目承诺。基准必须对比“已合理优化的 TIFF/COG＋固定 VRT”和“同一目标格网 Zarr”，分开记录省去重复 warp 的收益与格式/布局本身的收益。

## 5. Xarray、STAC 与开源模型的互操作合同

### 5.1 不把任意 Zarr 等同于可直接打开的 Dataset

固定逻辑 Dataset：每个科学变量为 `(observation,y,x)`，`observation_id` 唯一，`acquired_utc(observation)` 为辅助坐标，x/y 为中心坐标。Zarr v3 写原生 `dimension_names`；v2 才用 `_ARRAY_DIMENSIONS`。`image/quality/validity` 多组结构由明确的适配器组装，或为每组提供完整坐标，不能假设打开根组会递归合并。[Xarray 编码合同](https://docs.xarray.dev/en/stable/internals/zarr-encoding-spec.html)

提供 `values="dn"` 与 `values="reflectance"` 两种显式模式。使用 Xarray 自动 scale 后不得再次 `/10000`；UDM 的零值和 false 常是有效信息，不能统一写 `_FillValue=0` 使它们变成缺测。[open_zarr](https://docs.xarray.dev/en/stable/generated/xarray.open_zarr.html) 对照 zarr-python、Xarray 和来源窗口验证真零、nodata、scale、时间和坐标。

`reflectance` 仅适用于已验证的 SR profile、单位和 scale；Visual 或未知辐射单位必须拒绝该转换，不能仅依据 uint16/波段数推断。若使用 `dn` 一词涵盖原值模式，接口文档还须标明实际产品单位，不能把 Visual 编码值解释为定量 SR。

采用 [CF 1.12](https://cfconventions.org/Data/cf-conventions/cf-conventions-1.12/cf-conventions.html) 中适用的坐标单位、grid mapping、时间和 flag 语义，不虚构 standard_name。STAC 可用于对外发现及来源交换，[Projection 扩展](https://github.com/stac-extensions/projection) 描述真实投影/形状/transform；它不替代内部 SQLite 事务和 Parquet 查询索引。

[GeoZarr 当前官方状态](https://geozarr.org/conventions.html) 将 proj/spatial/multiscales 三个核心约定列为 Proposal。可以固定具体版本做适配和验证，不能仅因保存了 CRS 属性就宣称已符合稳定 GeoZarr 标准。

### 5.2 借鉴开源实现时需要显式覆盖默认值

- ODC-STAC 的 `groupby="time"` 会将相同时间戳项放在同一平面，`solar_day` 会按太阳日分组；保留原始观测应显式选择 `groupby="id"`。默认 nodata 融合不等于 UDM 最佳景选择。[ODC-STAC](https://odc-stac.readthedocs.io/en/latest/_api/odc.stac.load.html)
- [stackstac 当前接口](https://stackstac.readthedocs.io/en/latest/api/main/stackstac.stack.html) 要求单波段资产，不能直接把 PSScene 8 波段 TIFF 当作已支持的单 asset；默认 topleft 坐标也需要与中心坐标合同核对。仅将同一 TIFF URL 重复八次不是正确的多波段适配。
- [TorchGeo](https://docs.torchgeo.org/en/stable/api/samplers.html) 可借鉴地理 patch/时间采样模式；[SITS](https://e-sensing.github.io/sitsbook/introduction.html) 展示规则时序训练和分类流程。它们是下游适配对象，不应成为入库命令必须安装的整套框架。

首期保留 Rasterio/GDAL＋Zarr＋PyArrow＋SQLite，补查询合同与一个可选 Xarray 适配。ODC 可用于独立小样本对照；不要为验证可行性同时引入所有工具。

## 6. 像元分类、patch 分类和变化检测

### 6.1 模型输入和输出

固定格网能稳定提取同位置的多时相谱向量，也适合 RF/梯度提升的分块特征和 CNN/时序网络的 patch。格式本身不提高分类准确率。

模型输入合同至少包括：

```text
image[T,B,H,W] + band_valid + quality_known + analysis_valid
acquired_utc[T] + observation_id[T] + time_delta/gap
grid/transform + bands/order/units/scale + source_snapshot
resampling/QA/temporal-view policy + label version
```

模型 artifact 冻结训练区域/日期、模型 hash、训练软件、特征顺序、归一化/插补/阈值和概率校准。输出类别、可选 class probability、有效性、支持观测数、模型/输入快照和格网；云/景外是 unknown，不是背景类。

标签按同一目标 geobox 对齐；类别重采样使用 nearest 或定义好的类别聚合，禁止 bilinear 生成中间类别。整个地块标签不保证每个边界混合像元都是纯类别；对边缘样本应标记支持范围、缓冲距离或标签不确定性。

### 6.2 不规则观测与模型时间轴

能够消费不规则时间的模型直接接收时间戳和 mask。需要固定时点的模型，建立独立 `model_view`：固定时间 bins、同日选择/合成、最大允许缺口、插值规则及每个时间点的来源支持。保留原始观测层，不把填补值当真实观测。

若要合成真实谱向量，medoid/最佳观测选择可保留同一来源的多波段关系；逐波段 median 可作为统计特征，但不伪称一次真实成像。[Flood 原论文](https://www.mdpi.com/2072-4292/5/12/6481) 算法仍需在 Planet 数据上独立验证。

### 6.3 防止得到虚高分类精度

先按部署目标划分空间/地块/时间，再生成训练 patches。同一像元观测及其修订/重复提取，不得作为重复监督样本分散到训练和测试；重叠 patch 中的重复观测与标签也要防止泄漏。对同一地理像元用过去观测训练、未来观测测试，可以是合法的预测评估；是否隔离全部空间位置和缓冲区取决于部署目标。如果评估跨景泛化，再按源景隔离，不能一概要求所有源景永不跨 fold。

跨区域部署留出区域，跨年度部署留出年度/未来时间；同时要求两者独立时使用组合划分。归一化、特征选择、插补、阈值与概率校准只在训练折拟合。实时监测不能使用预测日期之后的数据；年末回溯分类可使用预先定义的全年窗口。[Roberts 等关于依赖数据交叉验证的研究](https://florianhartig.github.io/publications/roberts2017cross/)、[scikit-learn 验证文档](https://scikit-learn.org/stable/modules/cross_validation.html)

Planet 观测不等间隔，不应直接按行数套用 TimeSeriesSplit 并假设每折覆盖同样长的时间。训练验证和正式面积抽样验证也不能混为一组数据。

### 6.4 分块推理与变化检测

storage chunk 不等于模型 patch。CNN 读取 halo，写中心有效区或按固定权重融合重叠预测；用小图整幅推理与分块结果对照，避免 tile 接缝形成假地类边界。跨 UTM 区 patch 需要显式目标格网，不直接拼接坐标相异的数组。

严格像元变化检测须先通过局部配准质量门槛，并明确采用两期共同有效域，还是经过有证据填补后的完整域。云掩膜变化、景覆盖变化、源修订和模型版本变化不能直接解释为土地变化。不同日期重叠 Scene 在最终地图中必须有唯一选择/融合规则，否则面积会重复计算。

## 7. 面积估算：应支持三种不同结果

### 7.1 面积定义与几何权重

本方案默认面积指参考椭球上的水平面积，不是随坡度增大的三维地形表面积。设 `P_i` 为像元，`G` 为 AOI 与该分区唯一 owned-area 的交集，定义：

```text
a_i = ground_area(P_i intersect G)
A_map,k = sum(a_i * valid_i * indicator(predicted_class_i == k))
A_requested = ground_area(G)
A_valid = sum(a_i * valid_i)
A_unknown = A_requested - A_valid
```

若多分区覆盖同一 AOI，先取唯一 owned-area，再求和。`A_unknown` 不能自动归为非目标类，也不能把晴空子区的类别比例无条件外推到全地块。输出字段包括 `area_method`、椭球/CRS、geometry_version、grid、model/QA/time-view、valid/unknown 面积及单位。

[exactextract](https://isciences.github.io/exactextract/operations.html) 的分数覆盖适合边界像元积分；中心点法/all_touched 保留为快速计数模式，不能把两者结果都叫精确面积。`fraction × cell_area_m2` 在小像元内地面面积尺度近似不变时是高效近似；严格需求则计算相交多边形的椭球面积，并校验边缘加密、孔洞方向、日期线和容差。[pyproj Geod](https://pyproj4.github.io/pyproj/stable/api/geod.html)

建议每个固定 grid 缓存 `cell_area_m2`，跨时相复用；可先逐块计算，之后在满足预设误差界限时使用更紧凑近似。exactextract 的覆盖比例解决几何相交，不校正分类误差、定位误差或混合像元。`area_cartesian` 在 UTM 中仍是投影面积，不能当椭球面积开关。

### 7.2 本地投影计算说明问题有多大

下面将给定位置附近一个示意投影像元的四角反算至 WGS84，并计算椭球多边形面积。它不是特定 Planet Quad 验收，也不含地形坡度；对这些小像元，四角间测地线近似足以说明尺度差异。复现脚本和结果见 §4.1。

| 投影/位置 | 投影像元面积 | 椭球面积约值 | 直接投影面积/椭球面积 |
| --- | ---: | ---: | ---: |
| EPSG:3857，4.77 m，纬度 0° | 22.7529 m² | 22.6006 m² | 1.0067 |
| 同上，30° | 22.7529 m² | 17.0073 m² | 1.3378 |
| 同上，45° | 22.7529 m² | 11.3763 m² | 2.0000 |
| 同上，60° | 22.7529 m² | 5.7073 m² | 3.9866 |
| UTM32N，3 m，9°E/30°N | 9 m² | 9.0072 m² | 0.9992 |
| UTM32N，3 m，12°E/30°N | 9 m² | 8.9886 m² | 1.0013 |

UTM 的区域畸变远小于上述高纬 Web Mercator 示例，但仍非严格等积。是否可接受直接乘 9 的近似，应由面积误差预算决定并标注。[PROJ UTM](https://proj.org/en/stable/operations/projections/utm.html)、[Web Mercator](https://proj.org/en/stable/operations/projections/webmerc.html)

无需为了面积统计必然重投影所有分类图；原分析格网加面积权重即可。若使用等积统计格网，也须处理原分类图到目标格网的类别/分数转移及 AOI 边界，不能以“等积”替代这些处理。

### 7.3 地图面积、概率期望与误差校正

| 结果 | 含义 | 不应宣称什么 |
| --- | --- | --- |
| 地图类别面积 | 上述 `A_map,k` | 不能自动认为等于真实地类面积 |
| 概率加权面积 | `sum(a_i * valid_i * probability_i,k)` | 依赖概率校准；不是自动无偏，也不能假设像元独立给出可靠 CI |
| 独立样本校正面积 | 用概率抽样参考样本、抽样权重和误差矩阵估计 | 不能拿训练集混淆矩阵代替独立验证 |

[Olofsson 等 2014](https://nottingham-repository.worktribe.com/output/728216/good-practices-for-estimating-area-and-assessing-accuracy-of-land-change) 的建议包括概率抽样、可靠参考标签、面积加权精度矩阵、面积估计及置信区间。下面限定为按地图类别分层，层内按地面面积均匀随机抽点，或对等面积单元做简单随机抽样。设总域面积 A，层权重 `W_h=A_h/A`，参考样本中真实类别 k 的比例 `q_hk=n_hk/n_h`：

```text
A_hat,k = A * sum_h(W_h * q_hk)
SE(A_hat,k) ≈ A * sqrt(sum_h(W_h² * q_hk * (1-q_hk)/(n_h-1)))
```

这里 SE 为小抽样比近似，每层须有 `n_h≥2`；不足时不能计算此形式的 SE。面积不同的 UTM/Quad 像元若被等概率抽取，样本类别比例不自动等于地面面积比例，应改用与设计一致的权重。所有目标域必须具有非零抽中概率；unknown/cloud 可纳入独立层，否则明确估计域仅为有效区域。实际项目须处理有限总体修正、小样本/稀有类、空间簇样本、参考标签误差及置信区间方法；不能因某层未抽到错误就宣称该层零不确定性。

## 8. 必须实施的验证，而非仅完成读写测试

### 8.1 性能实验矩阵

| 查询 | 样本设置 | 比较布局 |
| --- | --- | --- |
| 单点完整时序 | 同一 tile 的 8/32/128 个观测 | TIFF/VRT、原不可变 Zarr、可选重分块视图 |
| 批量点 | 稀疏点及聚集点，逐点与按 chunk 合批 | 相同布局，检验重复解码是否减少 |
| 小地块/窗口 | 含洞、多 tile 边界和低有效覆盖 | 不同空间 chunk；完整 ROI 分母一致 |
| 分类 patch | 128/256/512 等候选 patch，含 halo | chunk 与 patch 对齐及不对齐情形 |
| tile 时序特征 | 全 tile 的统计/模型输入 | 空间型与时间型布局，受限内存 |

记录总耗时与 P50/P95、首次打开元数据时间、读取/解码字节、请求/逻辑块数、峰值内存、CPU、文件数、写入体积及建库成本。区分冷/热缓存；在无法可靠清空 OS 缓存时如实标记，不把第二次快读称作冷读。正确性核对使用相同来源、格网、mask、scale 与输出选择。

ROI 查询应只访问相交块，增加不相关 tile 不应使像元解码量增长；批量点合并应减少重复块读取；构建/扫描内存应受块和并发数约束。具体交互延迟目标根据硬件和应用需求冻结，文献不能替代本机 SLO。真实源只有少量时，扩大数据规模的合成/重复样本只能验证调度，不能宣称验证了独立真实观测的科学质量。

### 8.2 科学与统计实验矩阵

| 实验 | 验收输出 |
| --- | --- |
| 同格网/重采样 | 直接复制精确一致；warp 与独立固定参数参考对照；nearest/可选插值分别报告 |
| 配准与格网相位 | 稳定地物局部位移分布；格网相位 ±0.5 像元、残余平移 ±1 像元对小地块统计的敏感性 |
| 掩膜/缩放 | 真零、nodata、UDM unknown、跨库回读；无双重 scale；各 mask 不错位 |
| 时间与来源 | 相同时间戳多景不丢失，来源修订不冒充新成像，规则 model_view 可追踪支持 |
| 分数覆盖 | 解析矩形/三角形、孔洞和小地块；分区面积和类别＋未知面积闭合 |
| 投影/跨区 | UTM/Quad/等积结果与椭球参考比较；owner-area 无重计；边界/日期线明确处理 |
| 分类泛化 | 每类 precision/recall/F1/IoU、混淆矩阵；部署匹配的空间/时间留出，不能只报随机像元精度 |
| 概率输出 | 校准评估和类别支持；概率期望与地图计数分开 |
| 分块推理 | 整幅参考与不同 patch/stride/halo 比较，无人为 tile 接缝 |
| 面积校正 | 独立概率样本、权重、参考标签协议、面积估计与 CI；不替换为训练精度 |

## 9. 对原实施计划的具体调整

1. **P0 增加下游合同**：稳定像元地址、面积定义、缺测/质量策略、分组时间规则和模型输入单位；保留原准确性修复任务。
2. **P1 同时交付 writer 和最小 reader**：不能只做到“写出 Zarr”。至少具备按索引的批量点、窗口、masked 返回及固定 generation；保持单写者和不可变分段。
3. **P2 同时做查询基准与小规模科学验证**：把 2048/512 标为候选参数，比较合理优化的 TIFF/VRT；只有有收益的热点任务才生成查询视图。
4. **P2 面积基础能力前移**：分数覆盖、地面面积权重、未知面积和唯一归属；独立样本误差校正随正式面积业务实施，不伪装成像元 reader 自带能力。
5. **P3 按需求扩展**：时间重分块/sharding、全球跨区、不同 profile、质量感知插值、正式分类和面积抽样。各产品独立验收。

上述调整遵循 Ponytail：核心入库仍复用现有依赖，先补真实需要的读取与统计合同；Xarray、ODC、TorchGeo、SITS、exactextract 按验证/下游需要作为可选适配，不一次引入整套平台。

## 10. 一手资料索引

以下为本次实际查阅并用于判断的 34 组资料。网页/主分支以查阅日期为准；正式接入时固定 release、schema 和测试环境。每项只支持所列范围，不构成本仓库验收证明。

| 编号 | 来源 | 本次使用的证据 |
| --- | --- | --- |
| S01 | [ODC GridSpec](https://odc-geo.readthedocs.io/en/latest/_api/odc.geo.gridspec.GridSpec.html) | 格网由 CRS、tile、分辨率和原点共同定义 |
| S02 | [ODC-STAC load](https://odc-stac.readthedocs.io/en/latest/_api/odc.stac.load.html) | 精确 geobox、分组、lazy 读取；默认值需显式核对 |
| S03 | [gdalcubes cube_view](https://gdalcubes.github.io/source/reference/ref/cube_view.html) | 不规则来源可生成规则分析 cube，时间聚合另有语义 |
| S04 | [HLS tiling](https://hls.gsfc.nasa.gov/products-description/tiling-system/) | 全球 UTM/MGRS 多分区与重叠 |
| S05 | [HLS algorithms](https://hls.gsfc.nasa.gov/algorithms/) | 原点相位、QA 重采样、辐射协调是不同处理环节 |
| S06 | [DEA Collection 3 grids](https://knowledge.dea.ga.gov.au/guides/reference/collection_3_summary_grid/) | 单次观测和汇总产品可以采用不同格网 |
| S07 | [PROJ UTM](https://proj.org/en/stable/operations/projections/utm.html) | 分区投影和尺度，不能推断等积 |
| S08 | [PROJ Web Mercator](https://proj.org/en/stable/operations/projections/webmerc.html) | 投影定义及纬度相关的面积问题 |
| S09 | [H3 cell statistics](https://h3geo.org/docs/core-library/restable/) | 同级单元面积不同 |
| S10 | [H3 hierarchy](https://h3geo.org/docs/highlights/indexing/) | 逻辑层级与几何包含不能混同 |
| S11 | [Wasting petabytes，2023](https://repositum.tuwien.at/bitstream/20.500.12708/187762/1/Bauer-Marschallinger-2023-ISPRS%20Journal%20of%20Photogrammetry%20and%20Remote%20Sensing-vor.pdf) | 特定 MGRS 格网的冗余反例 |
| S12 | [Zarr performance](https://zarr.readthedocs.io/en/stable/user-guide/performance/) | chunk 应匹配访问模式 |
| S13 | [Zarr sharding specification](https://zarr-specs.readthedocs.io/en/latest/v3/codecs/sharding-indexed/index.html) | 小读取块与较大存储对象分离 |
| S14 | [Dask chunks](https://docs.dask.org/en/stable/array-chunks.html) | 计算块与存储块应协调而非机械相同 |
| S15 | [Arrow Dataset](https://arrow.apache.org/docs/python/dataset.html) | 列裁剪、筛选与分区读取 |
| S16 | [GeoParquet 1.1](https://geoparquet.org/releases/v1.1.0/) | geometry/CRS 元数据与 bbox covering |
| S17 | [OGC COG standard](https://docs.ogc.org/is/21-026/21-026.html) | TIFF/COG 窗口/范围访问可作为性能基线 |
| S18 | [Xarray Zarr encoding](https://docs.xarray.dev/en/stable/internals/zarr-encoding-spec.html) | v2/v3 维度编码及组可读性 |
| S19 | [Xarray open_zarr](https://docs.xarray.dev/en/stable/generated/xarray.open_zarr.html) | mask/scale/fill 的显式读取语义 |
| S20 | [CF 1.12](https://cfconventions.org/Data/cf-conventions/cf-conventions-1.12/cf-conventions.html) | 坐标、CRS、时间、单位和质量 flag |
| S21 | [STAC Projection](https://github.com/stac-extensions/projection) | 对外交换真实投影和像元格网信息 |
| S22 | [GeoZarr conventions](https://geozarr.org/conventions.html) | 约定范围及当前成熟度，需固定版本验收 |
| S23 | [stackstac.stack](https://stackstac.readthedocs.io/en/latest/api/main/stackstac.stack.html) | lazy stack 思路和多波段资产限制 |
| S24 | [TorchGeo samplers](https://docs.torchgeo.org/en/stable/api/samplers.html) | 地理 patch 与时间采样实践 |
| S25 | [SITS book](https://e-sensing.github.io/sitsbook/introduction.html) | 规则时序、训练与分类流程 |
| S26 | [exactextract operations](https://isciences.github.io/exactextract/operations.html) | 分数覆盖和加权运算 |
| S27 | [pyproj Geod](https://pyproj4.github.io/pyproj/stable/api/geod.html) | 椭球面积与几何约定 |
| S28 | [Olofsson 等，2014，作者机构记录](https://nottingham-repository.worktribe.com/output/728216/good-practices-for-estimating-area-and-assessing-accuracy-of-land-change) | 概率抽样、误差校正面积与置信区间；机构摘要可检索，全文直连本轮未成功打开 |
| S29 | [AROSICS 作者论文](https://gfzpublic.gfz-potsdam.de/rest/items/item_2344888_3/component/file_2344895/content) | 局部共配准和 mask 辅助 |
| S30 | [Roberts 等，2017，作者页](https://florianhartig.github.io/publications/roberts2017cross/) | 验证划分应对应空间/时间依赖和泛化目标 |
| S31 | [scikit-learn cross-validation](https://scikit-learn.org/stable/modules/cross_validation.html) | 分组隔离和时序划分适用条件 |
| S32 | [Towards analysis ready data of optical CubeSat images](https://gfzpublic.gfz-potsdam.de/pubman/item/item_5007600_1/component/file_5007797/5007600.pdf) | CubeSat 的质量、几何和辐射处理需要分别完成 |
| S33 | [Optimizing Cloud-to-GPU Throughput，2025](https://arxiv.org/abs/2506.06235) | 读取器和访问模式影响实际遥感训练吞吐 |
| S34 | [Flood，2013，medoid 合成](https://www.mdpi.com/2072-4292/5/12/6481) | 保留真实多波段向量的时间合成思路 |

本轮计算自检通过，文献和代码证据支持继续实施；它们尚不能证明实际分类精度、面积无偏或某一查询延迟已达标。完成上述相应实验后，才对具体下游任务声明可用。
