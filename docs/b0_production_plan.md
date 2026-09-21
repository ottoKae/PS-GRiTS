# B0/Smonth 生产计划：P5a 历史偏差处置与 P5b 分批执行

**2026-09-21 执行状态｜P5b 已按冻结计划完成并达到累计 1,000 份。** 已有 P5a 数据和所列本地补验收通过；原始在线累计接收量未知，无法证明满足当时的 4 GiB 预算，也不能据此认定已经超支。旧报告的 `promotion_eligible=false` 与 `historical_online_budget_unknown` 永久保留。历史限制已按[处置决定](decisions/p5a_historical_budget_disposition.md)接受；P5b 从 `N0=112` 出发，新增 888 份均已提交并验证，实际累计接收 10,775,441,164 B，未超过 55.5 GiB 硬预算。具体见第 10.6 节、[既有执行证据](evidence/b0_production_execution_20260920.md)和[P5b 完成回执](evidence/p5b_execution_20260921.md)。

执行优先级：**第 10.6 节阶段处置与批准边界 → 已有回执及最终冻结配置 → 下文保留的历史设计**。第 1–9 节和第 10.2–10.4 节保留设计及验收契约，不构成本轮重新下载、补测试或重跑布局比较的任务；初始 16 MiB 缓存等描述不覆盖最终 64 MiB 配置。本次仅修订文档并只读核对既有 JSON，不新增技术验收结果。

继续固定 Smonth、年度 12 槽、`(1,512,512)` inner chunk、Morton 写序、尾部索引、Fused 管线、读取/codec 并发 1、范围合并 gap 1 MiB/上限 16 MiB、进程共享 64 MiB shard-index 缓存。最终配置在 `b0_sharding_20260920_v3/freeze/frozen_config.json`，其中 `config_sha256=d174f6a277a0d6fb85593b69b465e53b77a0a2c1d96e7368a8e3c4ef42ec3172`；后续批次记录所用版本与有效配置，沿用已有验收，不重新调参。

**以下为 P0–P4 的历史设计：年度基库与月级修订、标准读取与批量读取、shard-index I/O 与缓存。** 当时以 8 份选择、其余 40 份确认 Smonth 是否达到 B0 级读取性能；结果已记录。约 20–30 万级文件仍是全目录预算，不是全库 HDD 性能实测。

推荐保留已通过像元验证的 B0 编码，比较少量 Zarr v3 分片布局，再接入现有 SQLite 和实际读取工具。首选候选是 **一个波段的完整 Quad-month 对应一个 shard**；只有存储、读取和增量提交全部通过，才确定生产布局。

```text
原 JPEG 块，不重新量化 + Alpha / masks 无损编码
                    ↓
年度 (time,y,x) 数组，time chunk = 1，空间 shard
                    ↓
operations.sqlite：来源版本、活动表示、月份、样地窗口
                    ↓
resolve_many → 原生像元 / 无拉伸绘图 / 模型输入
```

这里的“原样”指原始分辨率像元、掩膜、地理定位和来源身份，以及 B0 复用的 JPEG 扫描码流；不承诺恢复整个 TIFF 文件字节，也不复制原 COG 的 overview。后续若生成预览缓存，单列其大小和版本。

## 1. 附录建议的采纳与修正

已对照附录、当前源码、本机 Zarr 3.4.0 / imagecodecs 2026.8.16，以及前轮真实结果文件。

| 问题 | 审查结果及本轮处理 |
| --- | --- |
| B0 是否有实际优势 | 有。48 份的 B0 为 582,425,939 B，A0 为 1,417,265,722 B；双方各检查 6,241,124,352 个波段/掩膜值，差异为 0。保留这项结论。 |
| 是否已完成生产实现 | 没有。试验按 Quad 将跨年来源压成连续时间槽，尚非年度 12 槽；resolver 主要是目录查找；生命周期用复制块和 JSON 模拟。 |
| 旧 B1 为什么慢 | 已知部分任务超过旧门槛，但原因尚未隔离。旧 B1 已使用 Morton 排列，默认运行 Batched 管线；不是“尚未升级到支持范围合并的 Zarr”。 |
| Fused 是否保证加速 | 不保证。它是显式启用的管线；JPEG 可走同步解码路径，但不适用其固定长度、未压缩 inner chunk 的 whole-shard 快路径。需测量。 |
| 构建时间是否可直接用于下载估时 | 不可。前轮 `build_seconds` 混入完整验证、目录统计和读取基准；峰值内存也是进程累计值。本轮分阶段、独立进程计时。 |
| 是否已验证真正的多时相模型读取 | 尚未。前轮模型主要是独立空间 patch，绘图可能重复同一历史月份；需加入真实 12/32 月序列和实际样地。 |
| 216 GB 是否是存储下界 | 不是。它是样本比率外推，不是熵下界、全库实测或容量保证；本轮不再寻找“额外 5 倍无损压缩”。 |

Zarr 官方说明 Fused 为 opt-in、范围合并与物理写序可配置；写序不保存在数组元数据中。因此必须记录构建配置，并核对实际 shard offset，不能只看重新打开后的默认属性。[官方发布说明](https://zarr.readthedocs.io/en/main/release-notes/#330-2026-07-30)

**验收基线也需明确变更：**前轮速度门槛的分母是 A0；附录本轮建议改为 B0。本计划明确采用“同一生产契约下的未分片 B0”作为分片对照，事先冻结门槛；这不改变旧 B1 的历史不通过结论。

## 2. 数据范围、位置与预算

本轮布局试验 **新增 Planet 请求为 0，新增持久 TIFF 为 0**。只读复用已下载的 48 份源和已验证 B0 编码块，来源清单与 SHA256 固定，不能按图像质量替换样本。

| 内容 | 本机位置 |
| --- | --- |
| 48 份原始来源 | `D:\PlanetScope_plot_validation\FC001_all_quads_cog_20260919\cog\`，按原 source plan 精确选取 |
| 8 份初筛证据 | `D:\PlanetScope_plot_validation\PSGRiTS_zarr_ab\pilot_20260920_v3\` |
| 48 份确认结果 | `D:\PlanetScope_plot_validation\PSGRiTS_zarr_ab\confirm_48_20260920_v1\` |
| 前轮模拟恢复证据 | `D:\PlanetScope_plot_validation\PSGRiTS_zarr_ab\lifecycle_20260920_v1\` |
| 旧生产库，保持只读 | `D:\PlanetScope_plot_validation\FC001_phase1_5quad_zarr\` |
| 拟建试验目录 | `D:\PlanetScope_plot_validation\PSGRiTS_zarr_ab\b0_sharding_<run_id>\` |

8 份用于布局选择；配置冻结后，再单列其余 40 份与全部 48 份的结果。40 份已在前轮出现，应称为“布局确认集”，不包装成从未看过的独立数据集。2048² 历史来源只有少数月份，不能循环复制为 12 月性能样本。

初始限额：一个构建进程、一个来源在途，进程 RSS 上限 2 GiB，新增试验文件上限 32 GiB；启动前核对目标卷实际余量并保留至少 100 GiB。到限停止产生新对象，保留已完成回执；不自动删除旧数据或验收证据。

## 3. 冻结像元与时间契约

- 产品仍为 Global Monthly Visual，独立 `image/band_1…4` 与 `image/mask_1…4`，全部为 `(time,y,x)`、原始 dtype。RGBA 分别为红、绿、蓝、Alpha，不改成文件字节数组或四维主数组。
- 每个年度基库固定 12 槽，`time` 继续使用整数 `YYYYMM`，1 月 slot 0。补月仅填对应位置，不重排历史数据；本轮新修订库也采用年度 12 槽，实际活动槽由索引指出。旧库单槽修订通过兼容读取处理。
- RGB inner chunk 对应原 TIFF tile，本批为 `(1,512,512)`；保留原扫描码流，给块补齐各自 JPEG 表，不重新编码像元。Alpha 和四个 mask 复用已验证的无损 Zstd 配置。
- 透明处 RGB、中间 Alpha 值及四个 mask 均保留。缺月、损坏和有效零值必须区分；Alpha 有效覆盖不是云量，没有 UDM2 就保留云量未知。
- 两代原生格网分开，保留 CRS WKT/EPSG、transform、宽高、波段颜色解释、nodata、scale/offset、tags 与来源产品信息。`quad_id` 或“2048/4096”不能代替完整 `grid_id`。
- 每份来源先核验压缩、dtype、颜色解释、平面布局、tile/strip、边缘块、JPEG 表及缺块。48 份适配成功不代表全部 25,826 份已适配。异常来源记录为不支持/待处理；不得静默改成有损编码、套用其他月份的表，或跳过后宣称全量完成。

读取以提交记录为准。Zarr 对不存在 chunk 返回 fill value 是正常行为，因此“读出了数组”不等于影像完整。生产读取和验收都要检查已提交对象清单、长度及状态。

## 4. 分片候选与文件数量

完整目录 `tooling/diagnostics/full_cog_20260919/quad_plan.json` 有 25,826 个 Quad-month：早期 5,861，后期 19,965；按当前来源身份共有 2,540 个 Quad-year。下面按已识别的两代格网、八个数组、所有块均物化计算，**是数据对象数量预算，不是扫描全库后的文件实测**。

| 布局 | 2048² 格网每数组 shard | 4096² 格网每数组 shard | 全量数据文件预算 | 定位 |
| --- | --- | --- | ---: | --- |
| B0-directory | 不分片，512² chunk | 不分片，512² chunk | 10,972,288 | 保真与速度基线，不直接全量推广 |
| S1024 | `(1,1024,1024)` | `(1,1024,1024)` | 2,743,072 | 小窗口诊断对照，统一使用达不到百万文件目标 |
| S2048 | `(1,2048,2048)` | `(1,2048,2048)` | 685,768 | 正式候选 |
| Smonth | `(1,2048,2048)` | `(1,4096,4096)` | **206,608** | 优先候选 |
| 分格网备选 | `(1,1024,1024)` | `(1,2048,2048)` | 826,432 | 仅早期格网确有速度问题时考虑 |

计算式：`8 × Σ[该格网 Quad-month 数 × (图幅边长 / shard 边长)²]`；未分片时用 512 代入。它比从 48 份平均文件数外推的约 1,280 万更符合当前目录构成。

Smonth 是 **一个月八个数据文件**，不是整张 RGBA 只有一个文件，也不是把一个年度塞进同一 shard。其他月份不需重写；局部读取仍可只解码对应 inner chunks。[Zarr 分片规范](https://zarr-specs.readthedocs.io/en/latest/v3/codecs/sharding-indexed/index.html)

需另外计入约 2,540 个年度库的数组元数据、时间坐标、来源清单、数据库、保留修订、预览及目录项。Smonth 采用本文索引编码时，纯 shard 索引约增加 176 MB；这不是新增图像压缩，也不能据此保证总占用。

**完整文件预算。** 按一个年度库含八个 image 数组、root/image 两个 group、一个 time 数组及一个 time 数据块；每个来源/表示一份压缩 manifest，另保留一份下载回执估算：

| Smonth 基础归档项目 | 文件数预算 |
| --- | ---: |
| 数据 shards | 206,608 |
| 八数组 metadata：2,540 × 8 | 20,320 |
| root/image group metadata：2,540 × 2 | 5,080 |
| time metadata + 坐标数据：2,540 × 2 | 5,080 |
| 来源/表示 manifests | 25,826 |
| 下载回执 | 25,826 |
| 年度写锁与初始化锁，上限预算 | 2,541 |
| SQLite/WAL、运行清单与其他记录预留 | 1,000 |
| **基础预算合计** | **292,281** |

此预算要求将当前额外的 `quad_metadata.json` 内容完整收入对应 manifest；如果仍保留独立文件，合计需再加 25,826，达到 **318,107**。P0 冻结实际文件规则，P1 按真实输出核对，不能通过遗漏回执来满足目标。此处未生成逐地块逐月 PNG；一旦保留预览，必须另计 `preview_objects`，同时报告文件总量和目录总量。

修订不复制整年。每新增一个保留的月级稀疏 revision，按 8 个 shards + 12 个年度形状 metadata/time 文件 + manifest/回执各 1 个，即 **22 个文件**预算。以 25,826 个来源分别有 1%、5%、10% 各发生一次修订、数量向上取整计算，额外为 5,698 / 28,424 / 56,826，归档约 **297,979 / 320,705 / 349,107** 个文件。重复修订按实际次数累计；额外 grid/profile、其他组件、锁和预览超出上述假设时重新计数。约 20–30 万描述的是基础量级，不是永久总量上限。

本地文件系统统一使用标准 v3 `default` chunk key encoding 的 `separator="."`，例如 `c.0.0.0`，减少每个对象附带的深层目录；它不改变数组或编码语义。基线和分片候选均采用同一规则，报告文件数与目录数。[标准键编码](https://zarr-specs.readthedocs.io/en/latest/v3/chunk-key-encodings/default/index.html)

## 5. 写入：搬运编码块，只增加标准分片索引

每个来源在内存中完成读取、来源哈希与解析。同一份受限大小的 seekable bytes 提供给 Tifffile 和 Rasterio；禁止自动溢出为临时 TIFF，超过上限就明确失败并记录。

```text
来源字节 → profile 检查 → 自包含 JPEG chunks / 无损 Alpha、masks
        → 完整 shard 组装 → staging 写入 → 全像元与编码哈希核验
        → 发布不可变对象 → SQLite 事务提交 → 释放来源内存
```

直接沿用当前 B0 的原块/table/自包含块哈希验证。分片时 inner JPEG bytes 必须与 B0 完全相同；不能调用普通数组赋值，让 JPEG codec 再编码一次。

manifest 同时保存八个数组的完整预期块集合、encoded chunk SHA256 和像元哈希；Alpha/masks 也覆盖。每个已提交来源/表示压缩保存一份 manifest，包含来源 Quad metadata；整 shard 哈希用于发布与完整审计，避免每个块再产生一个小文件。同来源不同布局的表示不能共用含不同物理定位的 manifest。

组包限定为标准 `sharding_indexed`：初值采用尾部索引、little-endian uint64 offset/length 和 CRC32C；只有第 8 节规定的条件诊断才能改测头部索引。Morton 仅控制 payload 排列，索引仍按正确坐标定位；验证 offset 边界、长度、缺块标记、CRC 和所有块覆盖。首版显式保存所有已提交月份的块，不用“全零省略”增加完整性判定分支。

前轮调用了私有 `_encode_shard_dict_sync`。执行时先确认是否有公共的预编码块封装入口；若没有，将标准 shard 组包装在一个小模块内，使用公开 buffer/Store 接口落盘，由官方 Zarr reader 交叉读取验证。私有 API 可用于固定版本对照，不能散布到 downloader、resolver 和业务工具，也不另造通用存储引擎。

## 6. SQLite 与 resolver：复用现有入口

继续使用 `operations.sqlite`，不新增平行的 `catalog.sqlite`。保留 `components`、`active_components` 的追溯用途，以显式 schema migration 扩展表示身份、store 登记和样地窗口。首轮在新输出根创建数据库；旧库只读。

| 索引内容 | 最小字段及职责 |
| --- | --- |
| 来源/组件记录 | series、mosaic、quad、component、month、source SHA、来源元数据路径；描述同一份科学数据 |
| 物理表示记录 | representation ID、source/commit ID、codec/layout version、grid ID、store ID、year、slot、manifest SHA；区分同源 A0、B0 和分片布局 |
| 活动指针/提交 | 已验证表示、commit generation、提交时间；一个事务发布所需数组，失败不切换 |
| store 登记 | 相对根路径、原生网格/波段 profile、年度、数组路径和冻结运行配置 |
| 样地窗口 | 官方 polygon ID、geometry version、样地与显示 AOI 类型、月份、quad/grid、`y0,y1,x0,x1`、相交/覆盖状态；允许一对多 |

现有 `commit_key=hash(logical_key,source_sha)` 不含存储布局，同 root 重跑会复用旧表示。必须增加独立的表示身份，不能伪造新的 source SHA 来强迫迁移。同月多个 Mosaic 不可仅按 month 任取第一个：由明确的产品选择记录确定活动观测；冲突则报错。

### 6.1 契约一：月级表示，共用年度基库，修订只物化一个月

**representation 的活动粒度是 Quad-month/component；store 是物理容器，可以是年度形状的稀疏库。** `representation_id` 绑定来源身份、月份/组件与 codec/layout；不同月份的表示可以指向同一个年度 base store，但拥有各自 manifest、slot 和提交记录。

年度 base 的 shape、时间坐标和数组 metadata 固定，允许向**尚未提交月份**增写新的对象；所有已提交对象不可覆盖。因此 base 是可补月的容器，并非整个目录从创建起不可变。修订新建独立 store，仍为 `(12,y,x)`，**只物化修订月份的八组数据**，其他月份没有数据文件，不从 base 复制，也不隐式继承。

```text
cubes/<series>/<grid>/<layout>/<quad>/2025.zarr
  image/band_1/c.4.0.0   # 5 月，其他七数组同理
  image/band_1/c.5.0.0   # 原 6 月，修订后仍保留
  image/band_1/c.6.0.0   # 7 月
revisions/<series>/<grid>/<quad>/2025-06/<representation_id>.zarr
  image/band_1/c.5.0.0   # 修订 6 月；只有 slot 5 被物化
```

对应活动映射：`2025-05 → base → slot 4`，`2025-06 → revision → slot 5`，`2025-07 → base → slot 6`。完整活动键包含 series/产品选择、quad、grid、month、component；不能仅用 `(quad,month)` 跨产品覆盖。新 revision 的八数组验证完毕后在同一 SQLite 事务切换；旧请求快照继续指向旧表示。

年度的“当前活动版本”由 SQLite 逐月组合；直接打开 base 看全年的结果只是基库版本，不自动覆盖 revision。ReferenceReader 与 BatchReader 都必须遵守此映射。稀疏 revision 未物化槽位的 fill value 不属于该表示的已提交观测。同源重打包也生成新表示，不复制未改变月份，不改变 source SHA。

样地空间映射复用完整目录的 `membership_catalog_path`，核验中央登记表的官方 ID 与 geometry hash。不要把 `sample_id` 的数字段当官方 ID；不要只用 centroid 判定 Quad，也不要把显示用缓冲区当研究地块。

窗口在原生 grid 中预计算并缓存，几何版本或 grid hash 变化就失效。索引可保存每月关系，或规范化为“polygon + geometry + grid 窗口”和月份连接；不建每个 chunk 一行的 SQL 索引。完整 3,890 × 128 请求日历有 497,920 项，缺观测也保留状态，不能用 inner join 悄悄丢月。

### 6.2 契约二：ReferenceReader 保证标准读取，BatchReader 只优化执行

两条读取路径共用同一个 SQLite 快照解析结果和输出契约；角色名称不要求两个类框架，可在一个小读取模块中实现。

| 路径 | 块读取方式 | 定位 |
| --- | --- | --- |
| `ReferenceReader` | 按已解析的 store/slot，用官方 Zarr array indexing 和已注册 codec 读取；不调用自制 range planner | 正确性参照，关闭优化时仍能独立读取 |
| `BatchReader` | `resolve_many` 规划唯一 inner chunks，按 shard 合并范围，使用同一已验证 codec 解码，再还原 ROI | 可选的性能执行层，不改变来源/月槽/掩膜语义 |

标准路径仍检查提交和对象完整性，不能退化为“裸 Zarr 返回零值就接受”。两路径逐值、逐 mask、逐月份/请求顺序对齐；还须各自对来源像元核验，避免共享解析错误使两者一起出错。禁用 BatchReader 不得导致归档无法读取。

官方范围合并主要处理一次 selection 内涉及的多个 inner chunks；连续调用三个独立 `array[roi]` 不等于跨 ROI 的批量计划。BatchReader 只使用标准分片格式与公开 Store/codec 接口，把必要的索引解析限制在小模块内，不依赖 Zarr 私有 planner。[Zarr 读取合并说明](https://zarr.readthedocs.io/en/main/release-notes/#330-2026-07-30)

`resolve_many(requests)` 的最小执行流程：

1. 一个只读 SQLite 快照查询活动表示、月槽和空间窗口，返回 commit generation；读取连接不执行建表、WAL 初始化或写锁。
2. 按 representation/store、月槽、band、shard 组织所需 inner chunk，合并重复 chunk 需求；不把离散样地合为巨大包络矩形。
3. 对同 shard 的非连续块请求合并读取；解码一次后分发给相应窗口，恢复调用者顺序。必须通过 I/O 计数证明合并生效，单纯排序后逐个 `array[...]` 不算完成。
4. 返回像元、有效性/缺月状态、来源 ID、commit ID、时间、CRS/transform 和请求顺序；同一次调用固定版本快照。

三个 shard 代表三个分组，不保证只有三次底层读：索引、合并间隙和单次范围上限都影响最终 fetch 数。对 B0-directory，同一批量路径也去重 chunk 请求；区别仅在无需解析 shard index。

只在显式关闭优化或已识别的不支持布局时回退 ReferenceReader，记录 `reader_used`、原因、次数及完整耗时。已提交对象缺失、坏 shard、CRC/hash 错误必须报错，不能用 fallback 掩盖。基准中有回退的请求单列；不得将它们排除后报告 BatchReader 成功性能。

跨 Quad 窗口应返回全部原生块及其定位，或在确认同一 grid 对齐时无重采样拼接。跨格网的固定模型张量需另给明确的目标网格和派生重采样参数；不得为凑成 N,T,C,H,W 而 reshape 或静默插值。归档不重投影。

### 6.3 契约三：先测并缓存 shard index，再考虑 decoded pixels

一个 4096² 的单波段 Smonth shard 有 64 个 512² inner chunks，索引序列化大小为 `64 × 16 + 4 = 1,028 B`；2048² 对应 260 B。规范允许头部或尾部索引，但索引缓存命中可直接消除重复读取/解析，先验证这一点，不立即扩大布局搜索。[分片索引规范](https://zarr-specs.readthedocs.io/en/latest/v3/codecs/sharding-indexed/index.html)

| 缓存 | 初始边界 | 使用条件 |
| --- | --- | --- |
| L1：store/数组 metadata | 64 个打开的 store，数组随 store 复用和淘汰 | 两条 reader 使用相同预算 |
| L1.5：已解析 shard index | 单进程 16 MiB 有界 LRU，计入解析数组和条目的实际内存估算 | 先做关闭/开启配对诊断；优先于像元缓存 |
| L2：decoded inner chunks | 最多 256 MiB，初始关闭 | 只有 L1.5 后仍证实重复解码为瓶颈才加入 |

上表是试验初值；最终冻结为进程共享 64 MiB L1.5，使用该最终配置验收实际读取入口。不得因历史初值不同重新选布局或缓存大小。

L1.5 缓存键至少包括 archive 身份、representation/store、array path、shard key、layout/index-codec signature，以及 manifest 中的预期对象身份/哈希。不能只按 Quad/month/slot，也不因无关月份提交而全局清空。索引首次读取通过长度、CRC、offset/length 边界及 manifest 校验后才缓存；缓存命中不再读索引，逻辑索引长度不累计为实际 I/O。

revision 使用新表示和对象身份，自然产生新键；旧快照可继续用旧对象的索引。不得缓存 staging 索引或跨提交缓存“对象不存在”。L1.5 不证明磁盘 payload 未变，完整审计仍按第 7 节执行并绕过缓存；发现对象异常或显式切换归档时驱逐相关条目。

ReferenceReader 首先保留官方索引行为，不为接 L1.5 修改 Zarr 内部代码。L1.5 优先接 BatchReader 的标准索引解析处；如运行时已提供等效缓存，先计数确认，避免重复实现。两 reader 的缓存差异作为单独优化因素报告，不能伪装成纯布局收益。

### 6.4 SQLite 查询验收

按实际 schema 为活动逻辑组件建立唯一约束，并覆盖常用的 `quad/grid/year/layout`、`polygon/geometry_version/month`、`series/quad/month` 查找；共享产品/网格条件不能漏掉。P2 保存正常 `resolve`/`resolve_many` 的 `EXPLAIN QUERY PLAN`：大表点查和窗口查找应命中索引，不逐地块触发 N+1 查询。允许扫描小的输入请求表，不笼统禁止所有 `SCAN`。

一次调用固定一个只读快照；SQL 查询数按有界请求批数增长，而非每个 patch 各查数次。记录 `sql_query_count`、请求数、批大小和 SQL 耗时；P0 冻结批大小，处理 SQLite 参数上限时有界分批，不以超长 SQL 换取名义“一条查询”。

## 7. 增量与恢复：真实写入链验收

一个 Quad-month/component 是提交单位，Visual image 的八数组同进同出；同一 Quad-year/profile 只允许一个 writer。严格执行第 6.1 节的 base/revision 关系。新月份的若干 shard 分别发布后，只有 SQLite 事务提交成功才整体可见；目录中的半成品不代表完成。

来源修订使用独立不可变目录和表示记录，验收后切换活动指针；同源布局更新同样新建 representation。写者不能覆盖活动文件，读者持有的旧快照继续可读。完成的月份重跑需核验来源/表示身份及完整对象清单，不能只检查目录存在。

发布顺序为：写 staging → flush/fsync 文件与 manifest → 校验 → 同卷发布 → SQLite 提交。数据库采用明确的 WAL/同步配置，记录 Windows 上验证到的保障范围：进程强杀恢复不能被描述成已经证明断电耐久性。发布成功但尚未登记的孤立对象，根据 manifest 重新验证后恢复提交；不自动清理。

用真实 writer、SQLite 和 resolver，在子进程中设置确定的故障点并强制终止，至少覆盖：

| 情景 | 必须结果 |
| --- | --- |
| 半个 shard、月份部分文件、发布前中断 | 新月份不可见，旧月份继续可读；重跑可完成 |
| 对象发布后、SQLite 提交前中断 | 未登记对象不被误读；恢复验收后只提交一次 |
| SQLite 提交后退出、同任务重跑 | 全部数组一致可读，不重复写块/提交 |
| 1 月→3 月→2 月、12 月→次年 1 月 | 固定槽位正确，跨年结果与请求顺序一致 |
| base 已有其他月份时补月/修订 | 原月份对象集合与哈希不变；revision 仅新增指定槽数据，不复制整年 |
| 同月不同 payload 修订，发布前后仍有读者 | 旧对象和旧快照可读，新请求看到新 generation；索引/像元缓存均不串版本 |
| 同一月份两个 writer | 锁/唯一性约束阻止相互覆盖，不产生两个活动表示 |
| shard 缺失、截断、空缓存时索引 CRC 错误 | 常规读者报完整性错误，不把 fill value 当有效零值 |
| 索引已有缓存后，磁盘索引被等长篡改 | 绕过缓存的完整审计检出并驱逐缓存；不承诺缓存命中时即时发现外部篡改 |
| 同长度 payload 位翻转，甚至仍可正常解码 | 完整 `quad-verify` 按 encoded/像元哈希检出；不能只凭解码成功放行 |

首版明确区分快速读取与完整审计：常规读取检查提交和预期对象存在/长度，索引 CRC 在首次读取或缓存未命中时校验。CRC 不保护 JPEG payload，已缓存索引也不能证明磁盘内容仍未变化；故障验收分别覆盖空缓存与已缓存状态，不保证即时发现每种等长位翻转。发布前必须完成全量哈希验收，模型批量生产前保留绕过缓存的完整审计回执。首版不为每个 ROI 强制整 shard 重读验 SHA；若以后需要逐次读取校验，应对实际取得的 inner chunk 校验，并单独测量成本。

修订和异常 TIFF 可用显式标记的合成夹具，不伪称 Planet 真实历史修订。48 份的 JPEG 表相同，必须补一个合法的不同 table 合成输入，证明跨月表差异不会改写已有解码配置。合成夹具只验正确性，不参与真实容量和速度统计。

## 8. 读取优化的有界试验

先做 8 份的 B0-directory、S1024、S2048、Smonth 四种布局。早期 S2048 与 Smonth 相同，按内容复用，不重复构建。所有候选使用相同年度结构、key encoding、manifest、数据库和 resolver，防止拿生产开销与精简原型比较。

P1 先以 ReferenceReader 核对 8 份写入结果；P2 才加入 BatchReader、I/O 计数和 L1.5 关闭/开启对照。8 份阶段只做其真实可用月份的性能测试及缺月功能测试；连续 12/32 月的性能确认留给 P3，不提前使用另外 40 份调参。

默认候选读取设为 Fused、Morton、一个 codec worker；先保留范围合并的既有 1 MiB gap / 16 MiB 上限。执行前记录完整线程设置，包括 Blosc、async concurrency 和环境；不同布局不能暗中使用不同并发。配置在打开数组之前生效，例如：

```python
with zarr.config.set({
    "codec_pipeline.path": "zarr.core.codec_pipeline.FusedCodecPipeline",
    "codec_pipeline.max_workers": 1,
    "async.concurrency": 1,
    "threading.max_workers": 1,
    "array.sharding_coalesce_max_gap_bytes": 1 << 20,
    "array.sharding_coalesce_max_bytes": 16 << 20,
}):
    # 在此范围内创建/重新打开数组和执行读取。
    ...
```

Fused/Batched 对照只适用于实际经过 Zarr codec pipeline 的路径；若 BatchReader 直接调用公开 codec 解码，记录 `decode_backend=direct` 及其实际 worker 数，不把未生效的 Fused 配置算成优化因素。各路径实际生效配置均进入冻结记录。

在 index-cache 关闭/开启的基本诊断之外，仅在 P2.5 初筛诊断做最多五项单因素复测；按已测瓶颈选择，不要求每项都跑，不做排列组合搜索：

- 同一 S2048 数据和请求，以 Batched 对照 Fused；基线也记录两者，区分管线与布局收益。
- 优先候选的 gap 改为 0，对照 1 MiB，比较最终读取次数与多读字节。
- 若 shard 的实测 offset 表明布局值得检查，Morton 对照 lexicographic；这需要重新组包，并记入回执，不能只改读端配置。
- 若存在 CPU 瓶颈，再测试最多 4 个 codec workers，与一个 worker 对照；公平应用于 B0 和候选。
- **仅当 Smonth 小窗口未过线，且独立计数与 cache 对照表明索引读取/解析为主要开销时**，做一次 `index_location=end → start` 复测；仅重包该候选，其他配置不动，不在四布局中全排列。先看 index cache 是否已消除问题，不能仅凭“索引在尾部”断言慢。

隔离管线差异时，两侧有效并发均为 1，显式固定 `async.concurrency`、`threading.max_workers` 和 Blosc 线程数；`codec_pipeline.max_workers` 不能控制 Batched。若另测各自默认并发，单列为运行配置比较，不能把差异全归因于 Fused 本身。

**FREEZE 后才进入 40 份确认集。** 冻结最多两种布局及 reader、Fused/Batched、gap/合并上限、Morton/写序、workers、index location、各级 cache 开关/预算、SQL 批大小、来源分组和请求清单，写入配置哈希。若早期格网需要小 shard，可按两代格网固定选择；不按“这张图好不好压”逐月挑布局。确认失败就记录当前方案失败，不能用确认集继续调参后仍称独立确认。

速度报告固定分成两对：`Reference/Smonth : Reference/B0` 用于观察标准路径的布局代价；`Batch/Smonth : Batch/B0` 用于观察批量路径。再单列同布局的 Batch/Reference 增益。P2 从已通过正确性的路径中选定正式 reader，门槛作用于同类正式 reader 的 B0 对照；若只在 BatchReader 下过线，明确写“依赖批量读取达标”。标准 reader 的正确性永远必过，但不要求它同时达到优化路径的速度。不同 reader/cache 配置不混算布局比值，B0 没有 shard index 的指标记 N/A，不给基线增加虚构开销。

### I/O 计数必须覆盖真实路径

诊断专用 LocalStore 仪表覆盖 async `get`、`get_sync`、`get_partial_values`，并分别记录 `get_ranges/get_ranges_sync` 的逻辑范围和最终 fetch。不能只包 async get，也不能让 WrapperStore 的转发绕过计数；保留同步能力，避免仪表本身使 Fused 降级。

每请求保存：SQL/定位耗时、metadata 打开耗时、shard/index 请求数、最终文件打开/范围读次数、返回字节、需要的唯一压缩块字节、实际解码块数、结果组装和输出耗时。区分不存在对象与零字节有效返回。

索引独立记 `index_requests`、`index_fetch_count`、`index_fetch_bytes`、`index_io_time`、`index_parse_time`、`index_cache_hits/misses/evictions/resident_bytes`；payload 另记 `payload_fetch_count/bytes/time` 与合并多读字节。命中 index cache 时该次 `index_fetch_count/bytes` 为 0；首次合并读取索引与载荷的，按实际 fetch 只计一次，再分摊用途。并发任务的分项时长可能重叠，不能简单相加当作墙钟总耗时。

`应用读取放大 = 最终范围读取字节 / 本请求所需唯一编码 payload 字节`，单列 index/metadata 和合并间隙；分母为 0 时填 NA。上层切片字节和底层读取字节不重复相加。这不是 HDD 实际物理读量，不能由 get 次数直接推算磁头寻道。

### 工作负载

先生成固定请求清单，所有候选共享；分别统计两代格网和具体任务，不用总体均值掩盖慢组。

| 任务 | 样本与输出 |
| --- | --- |
| 单月窗口 | 256²、512²、1024²；各格网、各尺寸每轮至少 100 个固定请求，覆盖对齐、跨 chunk/shard 边界、透明/中间 Alpha 和图幅边缘 |
| 共享 Quad 样地 | 选已有四个 Quad 内的实际登记地块；同时提取多个地块，对照串行读取；明确窗口、几何版本和覆盖状态 |
| 真正多时相 | W16 的连续 12 月与 2024-01—2026-08 共 32 月；另一个 Quad 的跨年 12 月，读原始时间顺序及缺月状态 |
| 模型输入 | 16 个 256² patch；单月 NCHW 与同网格 12/32 月 NTCHW，保留单独有效性掩膜；分别测 uint8 原始结果和明确的模型 dtype 转换 |
| 绘图 | 实际样地 12 月联系图、单月整 Quad 预览；RGBA 直出，stretch=none，gamma=1，月份不重复补齐；相同渲染器比较图像/PNG 哈希 |
| 异常/边界 | 缺月、补月、修订、格网切换、跨 Quad；缺少相邻真实来源时用夹具验拼接正确性，不伪造真实速度数据 |

每类重任务每轮至少 20 个预先固定请求，至少五轮独立进程、交替/平衡候选顺序；保留逐请求结果，再按轮汇总 p50/p95、范围与 B0 比值。单月窗口不少于每尺寸 500 次。不同年代缺少真实长序列时明确不适用，不复制月份凑数量。

分开报告：新进程首读（OS 缓存未知）、关闭应用缓存、仅 L1、L1+L1.5，以及有证据才启用的 L1+L1.5+L2。记录相同预热请求、缓存初始状态与容量；同 reader 的 B0/分片对照保持一致。只有具备受控证据才写“冷盘”；不清空全机缓存干扰其他工作。不将四个 Quad 的热缓存成绩直接当作全库 HDD 预测。

仪表用于定位问题；最终延迟另在关闭重型逐读日志时重复测量，报告仪表开销。构建接收、解析、组包/写入、完整验收、发布/SQL 提交各自计时；读取试验不再算进 build_seconds。

## 9. 验收与选择规则

| 指标 | 本轮事先冻结的门槛 |
| --- | --- |
| 编码与像元 | 原 tile/table/自包含 JPEG 哈希可追溯；分片前后 encoded RGB hash 一致；RGBA + 四 masks 全空间逐值差异为 0，包括透明处 |
| 索引完整性 | 八数组、shape/dtype、固定时间、CRS/transform、完整窗口集合、对象清单、来源/表示版本全部通过；空 manifest 不能算成功 |
| 双读取路径 | ReferenceReader 独立标准读取通过；BatchReader 对齐 ReferenceReader 和来源，回退可观察且不吞数据错误；修订快照和 index-cache 隔离通过 |
| 归档体积 | 同源同契约、相同 manifest/索引统计口径下，候选持久归档字节不超过 B0-directory 的 1.05 倍；另报 payload、shard 索引、provenance、SQLite、文件系统分配量及预览 |
| 文件规模 | 第 4 节完整预算按真实产物更新，包含数据、元数据、回执、来源记录、保留修订及实际保留预览；目标小于 50 万、硬门槛小于 100 万持久文件；另报目录项及 1%/5%/10% 修订情景，不靠删 mask 过关 |
| 读取速度 | 冻结的正式 reader/cache 下，相对同类 B0 对照，每格网、每个适用核心任务五轮汇总 p50 ≤ 1.25 倍、p95 ≤ 1.50 倍；此为本计划“B0 级”的定义，不等于速度完全相同。列出各轮波动与绝对 ms/s，结果不稳定则判证据不足 |
| SQL 定位 | 正常索引查找通过 EXPLAIN 审查；SQL 次数按有界请求批数增长，无逐 patch 的 N+1 查询；保留缺月与多 Quad 关系 |
| 生产可用 | 真正 resolver、年度/跨年、进程故障、缓存失效、只读旧库、无新 TIFF、离线独立读取和依赖声明全部通过 |

优先采用通过全部门槛的 Smonth；若不通过，选择通过的 S2048，或有证据支持且文件总量达标的两格网固定组合。S1024 的统一全库方案不满足当前对象预算。所有分片都不通过时，保留 B0 小规模库和报告，另提有界容器方案；不直接铺开千万小文件，也不临时放宽门槛。

体积外推按格网/历史时期分层给出低、中、高估计，并单列副本、staging、修订和可清除预览；216 GB 只保留为旧的粗估。下载时间应由后续真实接收→验收→提交吞吐和实际来源字节估算，不能用本轮内存/热缓存基准替代。

## 10. 代码落点和执行顺序

遵循现有仓库边界，抽取已通过的编码逻辑，不为四个布局分别建设 pipeline。

| 步骤 | 改动与产物 | 进入下一步的条件 |
| --- | --- | --- |
| P0 冻结输入与契约 | 固定 48 个来源 SHA、8/40 分组、依赖版本、目录/geometry hash、请求、门槛；明确月级表示/年度基库、双 reader、index-cache 身份及完整文件预算 | 三项契约落到 schema/接口约定；不缺来源；旧库只读；无试验数据覆盖 |
| P1 标准写入与读取 | 复用 `cube.py` 的 header/锁/校验；标准 shard packer、年度 12 槽、稀疏月修订、最小 schema 和 ReferenceReader | 8 份全像元/元数据对来源通过；补月不覆盖，revision 不复制全年；关闭优化仍能读 |
| P2 8 份初筛 | 四布局；同一解析快照上的 BatchReader；独立 index/payload I/O、L1.5 开关对照、SQL query-plan audit 和文件预算实核 | 双 reader 等值；瓶颈有计数证据；生成首轮配对结果 |
| P2.5 限定诊断 | 仅针对失败原因做第 8 节单因素复测，必要时只测一次 index end→start | 形成最多两种候选，或报告所有候选不通过 |
| FREEZE | 冻结布局、reader、管线、合并、写序、并发、index location、各级 cache、SQL 批大小和请求配置哈希 | 然后才能读取 40 份布局确认集作性能确认；不得边确认边调参 |
| P3 48 份确认 | 40 份单独确认、全部 48 份汇总；真实 writer 故障注入与独立依赖环境读取 | 布局、完整性、容量、性能与恢复通过，或明确记录失败 |
| P4 实际工具接入 | 接 `direct_quads.py`、CLI、preview、quality、verify 和样地 PNG 生成入口；本地 HTTP 流模拟有界接收/中断，不访问 Planet | 内存来源→像元 Zarr→真实使用链通过；完成第 9 节总验收，原始字节校验和无落 TIFF 可证明 |
| P5a 有界兼容性 canary | 64 份已冻结、下载并完成逐来源状态与本地补验收 | 保留旧报告自动晋级阻断；按第 10.6 节单独决定是否接受历史资源记录缺失 |
| P5b 分批推广 | 历史偏差处置决定生效后，独立冻结并批准后续批次，按去重来源累计至 1,000 份 | 新清单、预算、输出根和账本身份齐全且明确获批；不要求将旧 P5a 报告改成通过，也不自动扩容 |

已冻结的 P5a 清单覆盖 2016–2017 历史格网、2017 格网切换、2018–2020、2021–2023、2024–2026 等分层，含不同 Quad/Mosaic 和边缘样本。64 份实际只发现一类 JPEGTables，不能声称已经覆盖所有来源签名或未知格式。保留原始分层与清单，不按云量、大小或验收结果换样。

### 10.1 本次核对结果与补齐范围

| 项目 | 当前证据/代码 | 状态 |
| --- | --- | --- |
| 总接收预算 | `TransferBudget` 在 SQLite 中按 canary、来源和尝试持久记录实收与未结算占用 | 已实现并通过跨重启/失败测试；原 P5a 历史账本不存在，仍记 `unknown` |
| 单资产上限 | `_read_bounded` 在读取前同时受单资产和全局剩余额度约束，未知长度到边界即阻断 | 已实现并通过未知长度不多读测试 |
| 磁盘余量 | `--min-free-gib` 传入 B0/Zarr 直写路径，默认保留 100 GiB | 已实现并通过本地护栏测试 |
| HTTP 错误 | JSON 与直接影像 GET 分类处理 401/403、404、429、5xx；429 解析 `Retry-After` | 已实现并通过本地错误策略测试；无新增 Planet 请求 |
| 修订/表差异 | 合成来源覆盖真实像元变化修订和不同 JPEG 表跨月读取 | 已实现并通过本地测试；旧快照与活动版本均验证 |
| 绘图/质量 | `preview_zarr.py --resolve-active` 解析活动 representation；质量表区分影像提交、完整性和 UDM2 | 已实现并通过本地测试 |
| 冻结读取配置 | 生产读入口复用共享 64 MiB index cache；保留冻结布局、并发和范围合并参数 | 已接入并通过既有 pipeline 检查；未重新调参 |

这些是已完成的局部实现和仍保留的历史证据限制，不撤销已有布局/像元结果。原 P5a 没有持久累计预算，因此不能把后来建立的账本倒填为原运行合规证据。

### 10.2 在线资源限制：跨尝试、跨进程持久保留

**同一 canary 累计接收预算为 4 GiB（4,294,967,296 B），单资产上限为 64 MiB。累计值跨失败、重试、中断和整个命令重跑保留；到限停止新接收，不自动清零或扩大清单。** 保持一个来源在途、`workers=1`。

- 账本绑定 canary ID、原冻结清单摘要和输出根，实际文件为 `resource_budget.sqlite`；`operations.sqlite` 继续承担归档索引。逐来源/尝试保存原因、已接收字节、保守占用、开始/结束状态和剩余预算。缺失或损坏的账本不能被当成新任务从零继续。另存配置回执：预算、磁盘保留、重试限额、代码版本、最终读取配置和清单摘要。
- 计量单位是应用从来源响应流实际取得的 body 字节：包括后来失败、哈希/解析不通过、主动放弃以及重试重新接收的字节。成功写入的来源大小另列。元数据/错误响应请求单列；该计量不声称等于包含 TLS、协议头和网络重传的网卡流量。
- 每次有界读取**之前**事务预扣本次可读额度；返回后结算实收。崩溃时未结算的预扣保持占用，不能因进程死亡退回并重置预算。账本可分别报告 `received_bytes` 与 `uncertain_reserved_bytes`，限额作用于两者之和；存储复用不扣新来源字节，也不抹掉历史尝试。
- `Content-Length` 已知超限时不消费来源 body；未知/不可靠时每次读取量受单资产及全局剩余额度共同限制。达到边界而无法确认完整 EOF 时保守标为 `blocked`，不额外读一块用于探测。失败不改写为编码不兼容。
- B0 接收前、生成 staging 前、写入期间检查目标卷，保留至少 **100 GiB**，并计入本资产待写对象和 staging 的保守空间需求；不能假设压缩来源字节等于 Zarr 写盘需求。不足则停止新写入并记录 `blocked/disk_reserve`，已提交对象继续可读；不自动删除证据或落临时 TIFF。

HTTP 策略作用于实际 metadata 和影像 GET：401/403 不自动反复请求，保存 `blocked/authentication` 或 `blocked/permission`；404/无可用链接保存 `blocked/source_unavailable`；400 保存请求错误待修正。429 遵守有效 `Retry-After`（秒数或 HTTP 日期），缺失时用带抖动的指数退避；5xx/暂时网络中断用有上限重试。补实现先固定每类 GET 最多 3 次尝试、无 header 时退避 1/2 秒、单来源累计等待上限 120 秒；若服务端等待超过剩余上限，记录下次可重试时间并阻断，不能提前重试。阶段重跑保留尝试记录，超限项不自动重置重试次数。以上重试数是本计划的本地策略，不是 Planet 配额。[Planet 错误定义](https://docs.planet.com/develop/errors/)、[限流与 Retry-After](https://docs.planet.com/develop/rate-limiting/)。

**本地验证，不访问 Planet：** 用小字节限额驱动真实 B0 下载路径，覆盖已知/未知长度超限、流中断→重试、进程强杀→重跑、预算恰好耗尽、账本丢失、B0 写入期间磁盘不足、401/403 不重试、429 秒数/日期/缺省退避。报告尝试数、实际读字节、未结算占用和阻断原因；确认到限后不再调用来源读取。时间测试用受控时钟，不实际长时间等待；不把仅在 COG 分支通过的测试当 B0 证据。

### 10.3 逐来源状态与晋级规则

以冻结的 64 行清单为分母，左连接回执和验收记录；每行恰有一个最新状态，历史尝试追加保留：

| 状态 | 定义 |
| --- | --- |
| `passed` | 当前表示已提交并通过完整验收；已有同源结果也必须完成该核验才能复用 |
| `blocked` | 认证、权限、来源不可达、接收上限、预算、磁盘或重试上限导致未完成；保存具体原因 |
| `failed` | 编码适配、像元、空间定位、来源/编码哈希、完整提交或读取验收失败 |
| `pending` | 尚未处理或只有下载/旧回执，尚未完成本次完整验收 |

每行至少关联 series/mosaic/quad/month、source SHA、representation/store、grid/slot、尝试历史、完整验收报告和原因。不得仅遍历成功目录统计分母；替换/追加来源必须新建清单版本，保留原行与历史结果。

每份 `passed` 必须逐项核对：

1. 来源身份、月份选择与冻结清单一致；source SHA、原 tile/table/自包含块编码哈希和 manifest 可追溯。复用已有来源的 ingest 验证证据时核对其身份及完整性，不能把重新计算 Zarr 哈希伪称重新获取来源作比较。
2. RGBA **加四个 masks，共八数组**的完整预期窗口/块集合齐全；保留写入时逐值对来源的零差异证据，离线重验对象哈希、索引 CRC 与像元哈希。空/缺 manifest、少数组、少块均不能通过。
3. shape/dtype、原生 CRS/grid/transform、颜色解释、年度时间轴、月份槽及 committed/active 表示一致；无半提交可见对象，已提交文件存在且内容正确。
4. 从 SQLite 当前活动表示到实际绘图或模型入口的读取可用，报告版本身份；同源复用通过完整核验，不能只凭 `store_path.exists()`。

来源计数门槛固定为：

```text
expected = 64
passed = 64
blocked = failed = pending = 0
```

该计数是必要条件；**资源护栏本地验收、修订/不同表补验收、有效运行配置核对也必须通过**。已有 `canary_sources.csv` 和 `canary_stage_report.json` 记录了这些状态及历史限制。当前历史预算门槛不可追溯，旧 `promotion_eligible` 因而始终为 `false`；不得手工改为 `true`。第 10.6 节提供独立的历史偏差处置与 P5b 批准路径，不改写 P5a 的技术或资源结论。进程退出码、旧 `verified=64` 或 header 解析成功均不能代替阶段决定。

### 10.4 两项修订边界与实际入口

**实际像元变化修订。** 保留现有“来源字节不同、解码像元相同”的身份测试，新增一个合法合成修订，使目标 ROI 的解码像元确实改变。发布前先打开并持有旧表示快照、reader 和已预热的索引缓存；发布后在同一进程中分别通过旧快照和新 resolver 请求读取。验证旧值仍可读、新请求得到新 generation/新值、其他已提交月份不变、base metadata/已提交对象哈希不变、revision 只物化目标月。开启的缓存路径与关闭优化路径均验证；不为测试引入新的像元缓存层。保留修改前后 ROI 哈希、差异像元数、表示身份和缓存证据。

此修订必须经过实际预览或模型入口。当前 `preview_zarr.py --store` **仅展示指定物理 store 的版本**，直接打开 base 不会合并 revision。保留该模式并标明其版本；补验收时用 SQLite resolver 获取目标月活动 representation，再把解析出的 store/slot 交给现有渲染器，验证 PNG 的像元及版本标记。固定 `stretch=none`、`gamma=1`，不改网页或重新设计预览工具；旧物理 base 预览不得标成“最新活动影像”。

**不同 JPEGTables 的合法跨月来源。** 在内存生成两份能被 Rasterio/Tifffile 正确读取、相同原生 grid/兼容像元布局但 JPEG table SHA 不同的合法合成来源，分别写入同年不同月份。按每份来源自身的解码结果检查八数组，不要求两个月份彼此像元相等；检查各自 table/tile/编码哈希、全空间像元、索引 CRC、第一月对象不变。预热第一月缓存后交替读两月，证明第二月没有沿用第一月表。仅拼接 `b'tables'`/`b'scan'` 的标记单测不满足该验收。若实现按表分开物理表示，保留表隔离并通过 resolver 读到两月，不能强行共用错误解码配置。

两项均使用独立本地测试根与合成来源标识，不改真实归档、不增加 Planet 请求、不参与真实容量/速度统计。补验收回执见 `tests/test_p5a_contracts.py` 和 `qa/p5a_supplemental_report.json`。

### 10.5 数据可读性与已有 P5a 结果

保留质量表的 `missing_image_or_udm2` 兼容枚举，同时输出互相独立的字段：`image_committed`、`image_integrity_status`、`udm2_present`、`cloud_fraction`、`quality_reason`。完整影像缺 UDM2 时为 `true / verified / false / null / missing_udm2`；影像缺失或损坏分别报告，不将未知云量转为零或缺图。影像提取依据提交与完整性状态，质量表只描述云量是否可计算；质量结果不能替代像元完整性审计。跨 Quad 样地另报告预期/已提交/有 UDM2 的 Quad 数和覆盖状态，不能以其中一块成功代表整地块完整。

本次已有 64 份数据在 `D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\archive\`，继续使用该清单与证据。原 `quad_plan.json` 的 **LF 规范化 UTF-8 文本 SHA256** 为 `dd274fedbed46694d647311bb4b550893831e3d863a284932b84d38eeb46e29a`；当前 CRLF 文件原始字节 SHA256 为 `708ad0b3b7b47ad91040afa608d9f97c83d87259c0cf79030be51b482374e611`，两者对应同一清单。保留冻结文件，另写执行报告；冻结时的 `frozen_not_executed` 不作为当前执行状态。

已有成功来源字节为 **734,959,023 B**，它不包括未留账的失败/中断接收量，不能追认成历史累计流量或“原运行已强制 4 GiB”。历史累计接收记 `unknown`，已知成功字节作为下界单列。新账本不能倒填零或只填成功字节来腾出预算；本次补验收新增在线来源预算为 **0**。如确需重新获取损坏/缺失来源，原行保持阻断，另存恢复清单及独立明确预算后处理，不偷偷重跑全部 64 份。

执行顺序与结果为：

1. 已在现有 B0 路径补齐 10.2 的预算、磁盘和错误处理，并通过本地模拟与跨进程恢复测试。
2. 已完成 10.4 的两个合成测试、活动版本预览和质量字段；实际入口保留冻结布局并使用共享 index cache。
3. 已对原 64 份生成逐来源状态表和阶段报告，复用原有来源级写入/像元校验证据；没有改变原在线运行记录。
4. 当前 `expected=64, passed=64, blocked=failed=pending=0`，但阶段报告仍将 `promotion_eligible=false`，原因是 `historical_online_budget_unknown`。这不是数据失败，而是原运行资源合规无法追溯；不能写成原运行预算已通过，也不自动晋级。
5. P5b 后续已按第 10.6 节的独立路径获批并完成；新增 888 份全部通过，累计合格来源达到 1,000。该结果不消除 P5a 历史未知记录。此前 1.88/0.83≈2.27 仅是已测 payload 读取字节之比，不等于 HDD 物理读取放大，也不是全库 HDD 性能保证。

前轮已完成实现和本地补验收，并生成阶段报告。本轮同步历史与当前状态，保留原始报告。

以下工具接入要求保留为 P0–P4 的历史契约，不是本轮新增任务：依赖配置将 B0 生产读取所需 codec 放入正式可安装 extra，明确最小版本和冻结验证版本；注册 codec 后按 manifest 打开。不能只在开发脚本中 import，使其他环境遇到“未知 codec”。跨环境升级必须重新通过像元等值验证。

`tooling/preview_zarr.py`、`quad_quality.py`、`quad-verify` 统一使用提交感知的读入口；保留旧 A0/v8 的只读兼容。修复验收只循环现有 `window_hashes`、空集合也成功的问题：先证明覆盖完整，再核验值。

实际标注入口优先接工作区 `methods/windowed_CUSUM_pixelwise/tooling/diagnostics/ps_annotation_pilot_20260919/prepare_pilot.py`。它现在按 SQLite 分组打开 Zarr，需要支持新表示、JPEG 注册和边界窗口。`ps_local_review/serve_review.py` 当前只服务冻结 PNG/JSON，并不直接解析 Zarr；首版继续生成同格式资料包，不为了测试 resolver 重写网页，也不改人工判读数据库。

诊断代码放 `tooling/diagnostics/zarr_ab/b0_sharding_<run_id>/`；可复用的正确性测试放 `tests/` 或接已有 `tooling/check_pipeline.py`，临时数据放仓库指定 test 临时目录。真实验收结果保留在上述试验根；精简结论写入 `docs/evidence/`。本轮不引入 ZipStore、Icechunk、通用自定义 Store 引擎、Merkle 树或新云服务。

### 10.6 下一步：历史偏差结案与独立 P5b 批次

本节保留批准边界与执行顺序。历史偏差处置状态为 `accepted`；P5b 的累计起点、来源表、硬预算、输出根和执行版本随后获明确批准，并已按相同身份和持久账本执行完成。

**第一步：作出范围明确的历史决定（已完成）。** 项目负责人已接受“原 P5a 在线累计接收量无法追溯”这一已披露限制，决定 ID 为 `P5A-HISTORICAL-BUDGET-20260920-01`。决定只允许后续批次另行报批，不授权立即下载。原始阶段报告、`promotion_eligible=false` 和 `historical_online_budget_unknown` 均未修改；例外只涉及历史资源记录，不豁免任何未来护栏。

**第二步：独立冻结累计起点和新增清单。** 只读登记已有合格来源与验收回执；包括 P5a 的 64 份，并检查先前 48 份及其他归档是否属于同一目标范围、是否合格且可复用，不能直接相加。统计单位为 `(series_id, mosaic_id, quad_id, month)`，每条绑定选定的 `source_sha256` 和表示/归档位置。同源不同布局、重试、重复下载不增加计数；同一单位的修订单列版本，不用于凑足 1,000。合成来源、缺失或未验收来源不计入。

```text
S0 = 本阶段范围内已有合格、可复用、去重后的来源集合
N0 = |S0|
Snew = 冻结目标集合中尚未被 S0 覆盖的来源
N0 < 1,000 时的目标：|S0 ∪ 新增已验收来源| = 1,000
新增所需数 = max(0, 1,000 − N0)
```

盘点结果为 `N0=112`：P5a 的 64 份与布局确认集的 48 份来源身份互不重叠，且都能关联来源 SHA256、验收回执和现有归档位置。旧生产归档中的 2,623 条 component 记录没有同等级的 B0/Smonth 逐来源验收，因此未计入。新增所需数为 888。复用只引用已有位置和匹配回执，不为计数复制或重下载。

**第三步：形成并批准 P5b 批次文件（已完成）。** 冻结目录为 `tooling/diagnostics/zarr_ab/p5b_20260920/freeze/`：`source_inventory.csv` 含 1,000 个唯一来源单位，`p5b_quad_plan.json` 含 888 个新增来源，`p5b_batch_plan.json` 固定预算、路径、版本和命令，`environment.json` 固定实际源码快照与依赖，`execution_approval.json` 记录随后取得的明确批准。计划身份 SHA256 为 `befabd458873f313a2d7de8473542100256dc3fa016d6e56a265ad4a281deedc`。

| 内容 | 批准前必须明确 |
| --- | --- |
| 范围与分母 | series、月份、Quad、目录快照、复用/新增行、`N0`、累计目标 1,000、各批来源数及清单摘要 |
| 资源预算 | 本批新增接收硬上限（明确字节数）、预计成功字节另列；失败/重试/中断及保守占用均进入新账本；不以预计成功字节代替预算 |
| 路径与身份 | 独立 `stage_id`、批次 ID、输出根绝对路径、账本身份与清单绑定；已有 P5a 根和账本状态保持原样 |
| 运行版本 | 实际执行代码提交或源码快照摘要、依赖版本、冻结配置标识、有效运行参数；仅有旧 HEAD 不能代表含未提交代码的运行版本 |
| 既定约束 | B0/Smonth；初始 `workers=1`、单资产 64 MiB、至少 100 GiB 磁盘余量；不调 reader/cache/layout 参数 |
| 批准依据 | 历史处置决定 ID；本次获批的清单摘要、预算、输出根、批准人及时间；任一核心范围变更需新版本和明确批准 |

新阶段接入现有持久预算机制；预算值和身份必须实际传入执行路径，不能只存在说明文字。具体命令随冻结清单生成，仅使用现有 CLI 支持的参数。本轮不新增审批框架、`--force` 开关或解除旧 P5a 阻断的代码。

本次冻结的新增接收硬上限为 `59,592,671,232 B`（55.5 GiB，即 888×64 MiB），失败、中断、重试和活动保守占用均计入同一新账本。112 份既有来源的实际大小中位数为 15,379,180 B、p95 为 21,760,553 B；据此外推 888 份成功来源约 13,656,711,840 B（中位数情景）至 19,323,371,064 B（p95 情景）。这些估计不替代硬预算。新增来源按五个阶段分配为 130/109/224/226/199 份，组成 28 个本地批次，前 27 批各 32 份、末批 24 份；首批最大保守占用 2 GiB。

**第四步：获批后执行既定有限批次。** 新账本从零开始只表示新批准阶段尚未接收来源字节；项目历史总接收量仍为未知。原 4 GiB 不向新阶段结转，也不计算“旧预算剩余”。同一新阶段的重跑必须继续同一账本，不能以新进程、新文件名或子批次重置预算。输出根中引用的旧数据不增加新传输字节；既有数据可用性与历史资源结论分别记录。

新批次只在“历史处置已获接受 + 当前批次清单/预算/输出根已明确批准 + 既定护栏有效”的条件下执行，不以旧 `promotion_eligible=true` 为前提。当前 `quad-stage-report` 仍服务原 64 份 P5a，不能直接当成 1,000 份 P5b 的分母或自动启动器。

**第五步：每批报告后，在已获批范围内继续。** 沿用完整性与四状态验收，记录新增合格来源、累计去重数、预算已用/保守占用/剩余、磁盘余量和失败原因。已一并批准的后续子批次按原预算继续，无须重复请求同一授权。只计新接收的传输吞吐；目标盘的读取 p50/p95、接收与提交吞吐、缓存命中、应用读取字节随实际使用统计，不再安排布局比较。云量仍不用于筛选，缺 UDM2 保留未知；超限、权限失败或来源不兼容保留原行，不能换样后冒称全部通过。到预算或累计 1,000 份即停止，不自动推广全库；未完成则据实报告，追加范围或预算另行批准。

P5b 已达到阶段完成标准：旧 P5a 结论可追溯，历史处置和执行批准均有独立记录；888 个冻结新增来源、活动表示、完整性记录、回执和成功预算来源完全一致，累计合格来源为 1,000。两次已恢复失败尝试仍保留并计入接收预算；阻断、未解决失败和临时残留为 0。到达累计目标后停止，没有自动推广到完整目录。

## 11. 最终交付

- `source_inventory.csv`、冻结配置/环境记录与 `requests.jsonl`：精确来源、网格、月份、身份及任务分母。
- `storage_summary.csv`：字节/分配量与 `data_shards,array_metadata_files,group_metadata_files,time_objects,manifests,receipts,revision_objects,preview_objects,other_provenance,locks,TOTAL_PERSISTENT_OBJECTS`；各项互斥计数，另报目录及 1%/5%/10% 修订投影。
- `read_trials.csv`、`io_trace.jsonl`：逐请求及逐轮耗时、两 reader 配对结果、fallback、独立 index/payload I/O、缓存及放大指标。
- `query_plan.txt` 与配置冻结记录：实际 SQL/索引计划、查询次数和批大小、reader/cache/layout 版本；无敏感参数。
- `integrity_report.json`、`lifecycle_report.json`：完整像元/编码/metadata 结果、真实故障点与恢复证据。
- P5a 补验收：`resource_guard_report.json`、变像元/跨表测试回执、逐来源 `canary_sources.csv`、`canary_stage_report.json`；记录已知成功字节、累计实收/未结算占用、历史不可追溯量、磁盘护栏、四状态分母与晋级条件。当前回执位于 `D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\archive\qa\`。
- 相同 ROI/月份的无拉伸联系图、模型张量校验记录、实际工具的兼容报告。
- 一份决策记录：选择哪个布局、为什么、哪些场景不适用、估计误差，以及下一阶段的有界在线计划。
- 本轮：[历史预算偏差处置决定](decisions/p5a_historical_budget_disposition.md)已生效；P5b 来源表、Quad 计划、批次清单、环境快照和执行批准均已冻结，[P5b 完成回执](evidence/p5b_execution_20260921.md)记录最终结果。

## 审查来源

- 用户附录：`pasted-text.txt`，SHA256 `7b6476197c6b338517a4db6196c762370957d1768e2eba9e94a25dcf0e3472a9`。
- 本次补充附录：附件 `8df9d1de-8159-4094-a63d-eea83eb79f47/pasted-text.txt`，SHA256 `6b5d666ba3c638500032ded738c093b7c9144afdce37baeb8bb1825188768e0c`；优先补齐其中三个生产契约，文件/SQL/兼容性检查随阶段实施。
- 本次 P5a 补审：用户关于累计接收预算、磁盘保护、四状态晋级、变像元修订、不同 JPEG 表和质量字段的审查意见；已对照 `cli.py`、`direct_quads.py`、`core.py`、`b0_archive.py`、preview/quality 入口及已有本地回执核实。HTTP 处理依据 [Planet 错误文档](https://docs.planet.com/develop/errors/)与[限流文档](https://docs.planet.com/develop/rate-limiting/)。
- [前轮 A/B 计划](cog_download.md)、[A/B 原始决策记录及审查补注](evidence/zarr_ab_decision_20260920.md)。
- 本地实现：[试验 writer](../tooling/diagnostics/zarr_ab/pilot_20260920_v1/run_pilot.py)、[读取基准](../tooling/diagnostics/zarr_ab/pilot_20260920_v1/benchmark_reader.py)、[恢复模拟](../tooling/diagnostics/zarr_ab/pilot_20260920_v1/verify_lifecycle.py)、[生产 cube](../src/psgrits/cube.py)。
- 设计采用 [ponytail](../../../.agents/skills/ponytail/skills/ponytail/SKILL.md) 的最小实现原则，以及 [ps-grits-stand-downloads](../../../.agents/skills/ps-grits-stand-downloads/SKILL.md) 的共享 Quad、来源追溯与缺失状态要求。
