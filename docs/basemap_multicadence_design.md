# Basemap 多产品、多周期 Zarr＋Parquet：审查结论与实现契约

更新：2026-09-27。新 `basemap-*` 管线已实现，本文描述实际行为；末节单列尚未实现的扩展。代码修改遵循 [Ponytail](https://github.com/dietrichgebert/ponytail)：复用现有格网、窗口写入、锁、校验及预算代码，用三个模块完成目录/计划、下载、归档，不预建十张关系表或通用调度框架。

**已解除月度和 Visual 布局限制。** 对账户通过 Basemaps API 可下载、具有完整地理信息的自包含 GeoTIFF Quad 主影像，新管线提供任意周期的发现、计划、接收、独立 Zarr 归档和 Parquet 索引。不同产品、Mosaic、来源修订、格网和波段布局不会写入同一个 store。已完成离线验证及真实月度、季度 Visual 各一 Quad 测试；其他产品/周期仍待线上验收。

当前交付范围是 **Quad 主影像**。独立的 UDM2、confidence、sourcetrace 和矢量 provenance 尚未接入新管线，每条归档记录明确保存 `delivery_scope=main_quad_image`、`ancillary_assets_status=not_requested`。“所有产品类型”不等于账户拥有全部订阅，也不代表完整附件包已实现。

半年/年度产品的目录存在性已另做无位置、无日期过滤和跨端点分页复核，见 [目录证据](evidence/basemap_multicadence_smoke_20260926.md)。当前 Key 未返回对应合成产品，不代表 Planet 全部产品中不存在。Scenes 的固定 UTM/Quad 派生格网、质量掩膜和恢复机制已实现，见 [运行指南](scenes_cube_usage.md) 与 [设计及验收边界](scenes_gridded_zarr_design.md)。

## 1. 上一版方案的审查与修正

| 审查点 | 原方案风险 | 本轮处理 |
| --- | --- | --- |
| 只从 series 找产品 | 漏掉独立/定制 Mosaic | 支持 series、直接 Mosaic ID、账户全部可见 mosaics；完整分页 |
| 仅允许少量已知 profile | 未来产品、非归一化 SR、SuperRes 被挡住 | 不设产品/周期白名单；未知字段保留，按 Mosaic 隔离 |
| 用波段数或名称判断产品 | Alpha 与 NIR 混淆；相同布局不同辐射处理混库 | 不从数量猜 profile；保留目录与真实波段头信息 |
| 把季度观测填到起始月份 | 伪造月度时间样本、覆盖其他来源 | 每个观测一个不可变 segment，不使用固定 12 槽 |
| 未核实语义就合并同一 series | 无法证明产品处理一致 | 当前 product_id 包含 mosaic_id；跨期读取必须显式选择 |
| 只以 mosaic/quad 标记完成 | 来源修订使旧计划漂移 | 源字节 SHA256 参与身份；计划固定表示；显式 refresh |
| B0 直接写入所有产品 | SR/float/不同 mask 受限或损失 | 新管线通用无损数值写入；B0 独立保留 |
| 预建多表与年度合并层 | 提交、迁移和一致性范围过大 | SQLite 账本＋一张不可变 Parquet 表；JSON 保留完整证据 |
| 从查询窗口生成名义周期 | 把推测当供应商事实 | acquisition 与 nominal 分开；后者当前为空 |
| 无权限产品中断全目录 | 已明确拒绝的 Quad endpoint 也可能返回 401 | 已知拒绝直接诊断；403/404 继续；未知权限 401 仍报认证错误 |

## 2. 产品覆盖及真实边界

产品、周期、区域是三个不同维度。官方当前列出周、双周、月、季，以及 Visual、SR4、SR8、SuperRes 等 Mosaic；实际可见/可下载集合取决于账户和区域。[Mosaics 产品目录](https://docs.planet.com/data/imagery/mosaics/)

| 产品/来源 | 新管线行为 | 保留的区别 |
| --- | --- | --- |
| PlanetScope/RapidEye Visual、全球或定制 Visual | 目录主影像走 GeoTIFF → Zarr | 来源卫星、颜色/处理属性、真实 dtype 和格网 |
| SR4、SR8，归一化与非归一化 | 保存真实科学波段及源文件中的 Alpha/mask | normalization/颜色目标原字段；未知语义不猜测 |
| SkySat Visual 定制 Mosaic | 账户目录提供可下载 Quad 时使用同一入口 | 不预设 4096 像素、4.77 m 或 EPSG:3857 |
| SuperRes Mosaic | 主影像通过通用入口归档 | 与普通 Visual 独立；confidence 独立附件未请求 |
| 单次、历史、自定义、未知 Mosaic | 不因未知 cadence/profile 拒绝 | 未验证语义保留；Mosaic 范围隔离 |
| 半年/年度系列 | 真实目录存在时可选 | 客户端不会制造不存在的供应商成品 |

SR 是否归一化不能从波段数判断；官方也列出 non-normalized 选择。[SR 说明](https://docs.planet.com/data/imagery/mosaics/surfacereflectance/)

SuperRes 的 confidence 有独立质量语义，主影像 mask 不可代替它。[SuperRes 说明](https://docs.planet.com/data/imagery/superres/)

支持范围是自包含 GeoTIFF 主影像。缺少 CRS、依赖外部 `.msk/.aux.xml/.ovr` 或当前 Rasterio 不能解码的文件会明确失败。可解释的目录 dtype、CRS、Quad 像素大小与真实头信息矛盾时，在提交前拒绝；未知字段保持 unknown。未逐产品线上验收，不能承诺任意未来交付格式都已经兼容。

## 3. 季度窗口与季度产品

假设 AOI 只涉及一个 Quad，目录完整且允许下载：

| 产品选择 | 查询日期（包含首尾） | 来源数量示例 | 本地结果 |
| --- | --- | --- | --- |
| 月度 series | 2025-01-01 至 2025-03-31 | 3 个 Mosaic | 3 份月度 Zarr segment |
| 月度 series | 2025-01-01 至 2025-06-30 | 6 个 Mosaic | 6 份月度 Zarr segment |
| 月度 series | 2025-01-01 至 2025-12-31 | 12 个 Mosaic | 12 份月度 Zarr segment |
| 季度 series | 2025-01-01 至 2025-03-31 | 1 个 Q1 Mosaic | 1 份供应商季度 Zarr segment |

前三行没有执行本地时间合成。季成品可能采用不同选景/拼接/辐射处理，不能默认是三张月度影像的均值。缺期、多 Quad、覆盖变化、同期间多个 Mosaic 和权限会改变实际数量。

```csv
window_id,plot_id,source_kind,start_date,end_date
W16_Q1_2025,W16_007360,basemaps,2025-01-01,2025-03-31
```

改结束日期即可请求半年或全年范围，产品仍由 series/Mosaic 决定。同一来源同时属于 Q1、上半年、全年窗口时，计划仅含一份该产品来源，`memberships` 保留三条关系；窗口和网络批次不改变产品身份。

## 4. 命令及选择规则

常规产品可重复指定 `--cadence weekly --cadence biweekly --cadence monthly --cadence quarterly`，多个值取并集；省略该选项时不限制周期。筛选依据 Mosaic 原始 `interval`，缺失时回退 series 元数据，绝不从名称或查询时间跨度推断。显式 Mosaic ID 也遵守周期筛选。`semiannual/annual/custom/unknown` 保留为兼容选项，不代表这些成品必然可用。选择规则记录在 catalog 与计划 memberships 中，不改变产品身份。

完整验证现已检查账本存在性、当前指针/摘要、所有索引查询列与 `record_json`、历史成员以及落盘 store 集合；缺账本或索引落后不会被当作空归档成功。历史快照仍按自身固定成员读取。修复与测试见 [发布前回执](evidence/publication_ready_20260927.md)。

完整 PowerShell 流程见 [README](../README.md)。安装 `.[quad]` 或 `.[quad,scenes]`，使用新的空输出根。新命令均需 `--output`，catalog 还需 `--aois`：

| 命令 | 功能 |
| --- | --- |
| `series` | 查看账户系列 ID |
| `basemap-catalog --series-id ...` | 遍历系列、Mosaic 和 AOI 相交 Quad |
| `basemap-catalog --mosaic-id ...` | 直接选择 Mosaic，无需属于 series |
| `basemap-catalog --all-mosaics` | 遍历账户全部可见 Mosaic，只检索不下载 |
| `basemap-plan --candidates ... --budget-gib ...` | 冻结已选来源、窗口关系、接收预算与文件/磁盘限制 |
| `basemap-fetch --plan ... --max-items N` | 预览计划前 N 项，包含已完成项 |
| `basemap-fetch ... --execute` | 下载/复用此前缀并发布索引 |
| `basemap-status` / `basemap-verify` / `basemap-index` | 查看归档、完整校验、重建 Parquet |

可重复 `--series-id` / `--mosaic-id`；省略 `--windows` 表示不限时间。同时用多个目录入口可能将同一 Mosaic 作为不同系列描述的产品分开，不承诺跨产品只下载一次。

目录结果为 `searches/<timestamp>/candidates.csv` 与 `catalog.json`。默认不选择；`--select-all` 仅选择目录合格项。手动只编辑 `selected` 列，其他列必须与冻结的 `candidate_json` 一致。已知 series/Mosaic `quad_download=False` 时，完整来源留在 `snapshot.sources`，逐窗口写诊断，不请求 Quad；Quad 自身拒绝则保留未选中候选。未知权限不等于已授权，下载时再次检查链接和 HTTP 结果。

空结果、未知时间、端点歧义、403/404 都保留诊断。未知权限的 401 及 429/服务失败仍按共享客户端规则重试或报错，不能为“完成全目录”吞掉全局认证/服务错误。

`--max-items N` 是前缀，默认 16。完成前 1 项后改成 10，会复用第 1 项并处理其余 9 项；重复传 1 不会下载全年。下载全部时按计划 `products` 长度设置 N。

## 5. Zarr 隔离与存储身份

Zarr store 通常是目录，不要求是一个 `.zip` 单文件。本版每份已验证来源版本生成一个不可变 store，观测维长度为 1；时序由索引和读取器组织。

```text
Basemap_native_v2/
  basemap-archive.json
  basemap.sqlite
  resource_budget.sqlite
  searches/<timestamp>/catalog.json + candidates.csv
  plans/<plan_id>/plan.json
  plans/<plan_id>/bindings/<product_hash>.json
  cubes/<product_hash16>/<grid_hash20>/<bands_hash16>/<quad_hash12>/<representation_hash32>.zarr/
    zarr.json
    image/band_1/...       # (1, height, width)，真实 dtype
    image/mask_1/...       # 源有效性 mask
    image/band_2/...
    provenance.json       # 每个窗口像元/mask 哈希
  index/current.json
  index/<generation24>/observations.parquet
  incoming/               # 可恢复的临时 TIFF 及回执
  .staging/               # 尚未提交的 Zarr
  locks/
```

| 身份/字段 | 当前定义 |
| --- | --- |
| `product_id` | 版本化 provider/service/series_id/mosaic_id/目录产品描述的哈希；`identity_scope=mosaic` |
| `profile_status` | `unverified_provider_metadata`；不虚构已验证的 profile 注册表 |
| `grid_id` | 实际 CRS、完整 transform、宽高；quad_id 相同不表示格网相同 |
| `band_schema_id` | 波段索引、dtype、描述、color interpretation、mask flags、nodata、scale、offset、unit 的哈希；不含逐景统计值 |
| `source_sha256` / `source_bytes` | 实际接收字节指纹与大小 |
| `representation_id` / `commit_key` | 完整冻结来源产品记录＋源 SHA256 的哈希 |
| `store_path` / `slot` | archive 内相对路径；slot 为 0 |

路径用缩写，完整身份保存在账本、Zarr attrs、Parquet；已有路径必须通过完整身份校验，碰撞/不一致会报错。不同名称或波段数量不作为唯一产品证据。

**当前 product_id 比业务产品类型更细。** 同一个月度 series 的不同月份也有不同 product_id。这使未知产品可以归档，又不合并未经验证的辐射语义。业务时序可明确选择多个 ID，物理分库仍独立。之后若建立验证过的 profile 注册表，可另做迁移/合并导出，不直接改变旧产品解释。

真实 TIFF 所有波段、存在的 Alpha 与 mask 都保留，不把 SR8 转为 RGB。按有限空间窗口无损写入并校验；默认空间 chunk=512、时间 chunk=1。`--chunk-size` 只影响新段，复用已有段不重新编码。临时 TIFF 提交后清理，源 SHA/头信息保留；这不是 TIFF 原件备份，也不保留原 JPEG 压缩字节。

旧 B0 的原 JPEG 块策略继续保留在 `quad-*`，新旧必须用不同输出根；新管线拒绝混写，旧库不会被自动迁移。

## 6. 时间与元数据契约

供应商名义合成周期与贡献影像采集范围不能随意互换。当前保存 `first_acquired/last_acquired` 原值并按可解析 acquisition range 筛选，不从名称或查询窗口生成 nominal 时间。[Basemaps OpenAPI](https://docs.planet.com/redocusaurus/basemaps-api-spec.yaml)

| 字段 | 当前解释 |
| --- | --- |
| `series_metadata` / `mosaic_metadata` / `quad_metadata` | 完整目录字段，递归去除临时 `_links` |
| `series_interval_raw` / `mosaic_interval_raw` / `cadence_raw` | 原始周期字符串 |
| `cadence_kind` | 只规范化已知别名；未知非空 custom，空值 unknown |
| `source_first_acquired` / `source_last_acquired` | 原字符串；排序时解析有时区 UTC，未知值保留 |
| `nominal_start_utc` / `nominal_end_exclusive_utc` | 当前为空，`period_evidence=unknown` |
| `temporal_status` / `source_endpoint_semantics` | acquisition 范围状态与未知端点语义分别记录 |
| `memberships`（计划内） | AOI/window/geometry/hash、查询起止、选择原因；不混入产品身份 |
| `header` | 真实 CRS/transform/大小、各波段属性、tags |
| `catalog_validation` | 可解释的目录 dtype/CRS/尺寸核验结果，未知规格保留 |
| `delivery_scope` / `ancillary_assets_status` | 主影像交付 / 未请求独立附件 |

CSV 日期包含首尾，查询内部结束为次日 00:00 UTC。范围确定时筛选 overlap；结束端点不明且恰好等于查询起点时不自动选中。未知时间候选仍可见，默认不选；明确 Mosaic ID 或审核后修改 selected 可以下载，但不因此声称覆盖某个自然季度。

当前没有独立 Zarr `time` 坐标数组；时间保存在 attrs 和 Parquet，观测轴靠身份定位。未知时间不填 1970 年或下载时间。Parquet 时间列当前为原字符串/空值，未承诺 Arrow UTC timestamp 类型。

## 7. Parquet 与读取

SQLite `observations` 是权威提交记录。发布时在归档写锁内读取固定记录集合，以内容哈希生成不可变 `observations.parquet`，最后原子替换 `index/current.json`。常用身份、时间、周期、路径可直接筛选，`product_json` / `record_json` 保留完整证据。当前一张表即可避免多表发布错位；计划/窗口关系保留在冻结计划和绑定文件中。

读取器只读已发布快照，不会跟随尚未发布的账本变化。传旧 Parquet 路径可固定历史视图；原段不改。读前核验快照身份、属性和像元/mask 清单，损坏不复用。

```python
from pathlib import Path
from psgrits.basemap_archive import read_timeseries

root = Path(r"local-data/Basemap_native_v2")
result = read_timeseries(root, product_id="实际完整product_id", quad_id="实际quad_id")
pixels = result["pixels"]["band_1"]  # (observations, y, x)
masks = result["masks"]["band_1"]
sources = result["observations"]
```

跨月份显式选择多个产品 ID，并固定快照：

```python
import json
import pyarrow.parquet as pq

pointer = json.loads((root / "index/current.json").read_text(encoding="utf-8"))
snapshot = root / pointer["path"]
rows = pq.read_table(snapshot).to_pylist()
# 在 rows 中核对 series_id / mosaic_id / cadence_kind / product_json 后选定来源。
chosen_product_ids = ["审核后的product_id_1", "审核后的product_id_2"]
result = read_timeseries(root, product_id=chosen_product_ids, quad_id="实际quad_id",
                         snapshot=snapshot, bands=[1])
```

只有相同 grid 和 band schema 可以堆叠，否则分别读取。多来源修订默认报歧义，必须用 `representation_ids=[...]` 明确选择；不按下载顺序决定最新。同日期不同 Mosaic 可并存，按源时间 UTC 排序，未知排后。父目录不能直接当作一个年度 `open_zarr` 数据集。

此 reader 当前核验完整段，并将所选数据堆叠进内存，适合有限来源集合；大范围空间窗口、懒加载和流式计算尚未实现。

## 8. 下载、提交、中断和刷新

1. 冻结来源、几何/窗口关系、总预算、单文件上限、磁盘余量、chunk 及哈希；相同普通计划有相同 ID。
2. 获取来源 OS 锁，检查计划绑定；有绑定则仅复用已绑定版本，无绑定可复用唯一匹配表示。
3. 调用 Quad 下载链接，不提交 Orders。认证只发送给严格 Planet HTTPS origin；外域签名 URL 不带 API key，降级 HTTP 和 URL 内嵌凭据拒绝。
4. 响应体有界接收，持久记账后写 `.part`，验证长度和 SHA，完整接收后写回执。预算包含影像体，不含小型目录 JSON。
5. 按未压缩像元＋mask 估计磁盘空间，校验真实头信息，stage 分块写入、逐窗口复验、重核源 SHA。
6. 归档写锁内将段重命名到确定路径，提交 SQLite，保存计划→表示绑定，清理匹配临时源。段已落盘但账本未提交时，可核验后补登记。
7. 完整源有回执时恢复入库，无须重下；提交后绑定/清理中断也可恢复。半截响应重下，不使用 Range 续传，历史接收量继续计费。
8. 执行失败也尝试发布已成功部分与预算报告；后续沿用同计划。某项失败停止本次执行，不把跳过计为完成。

强制退出可能丢失最后一次流量记账，恢复遗留 active 尝试时按整个 reservation 保守计入预算，不释放不确定流量。预算耗尽明确报错，不能删除账本虚增额度。

普通重跑始终固定原版本。要获取相同目录身份的供应商修订，运行 `basemap-plan ... --refresh` 创建新计划再 fetch：新 refresh_id 不改变产品身份，字节不同创建新段，相同字节复用旧段；旧计划继续绑定原表示。有多版本却无绑定的普通计划报歧义，需用既有计划或明确刷新。

## 9. 验证与线上验收

核心代码：[basemap_plan.py](../src/psgrits/basemap_plan.py)、[basemap_download.py](../src/psgrits/basemap_download.py)、[basemap_archive.py](../src/psgrits/basemap_archive.py)、[cli.py](../src/psgrits/cli.py)。离线测试覆盖：

- 多周期、独立 Mosaic、未知时间、多窗口复用、权限诊断、计划完整性。
- 3/4/5/8/9 波段、多 dtype、Alpha/nodata/mask、格网与语义差异、目录/实际 TIFF 矛盾。
- 多产品、多 Mosaic、修订与旧快照、像元/清单损坏、归档目录隔离、提交恢复。
- 预算失败计费、强制退出、刷新、误绑定拒绝、签名链接与重定向认证。
- 假服务端＋真实 GeoTIFF 的 `catalog → plan → preview → fetch → repeat → status → verify` 全流程。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tooling\check_pipeline.py
```

2026-09-26 本轮全套 49 项 unittest 及 `tooling/check_pipeline.py` 通过，包含旧 B0 与 Scenes 回归。

随后于同日完成一次真实月度 Visual 测试：2026 年 1 月、Quad `572-1019`，接收 18.902 MiB，512 个像元/mask 窗口核验通过，Parquet 一致，重跑接收 0 字节。详见 [测试回执](evidence/basemap_native_smoke_20260926.md)。这不替代其他产品/周期的真实验收；后续仍需逐类选少量 Quad，检查双产品不混库和刷新后旧快照不漂移。

同日追加真正的 `global_quarterly_2026q1_mosaic` 单 Quad 测试，接收 20.769 MiB；月度与季度在同一归档的 Zarr 路径独立，累计 1024 个像元/mask 窗口核验通过，旧月度快照和季度复用通过。完整账户目录没有半年或年度 Mosaic，不能把后两项记为通过。详见 [多周期执行回执](evidence/basemap_multicadence_smoke_20260926.md)。

## 10. 后续扩展，当前未实现

1. **独立附件：** 根据实际响应接入 UDM2、confidence、pixel provenance，按 role/来源版本/格网独立保存；未知质量不填 0 云量。
2. **验证过的 profile 注册表：** 明确 normalization、卫星、科学波段与处理语义，再提供较大分段的合并导出，保留旧段/快照。
3. **读取和索引效率：** 空间 window reader、UTC 类型时间列、计划/窗口查询表；有实际需求后再拆表。
4. **显式派生处理：** 重投影、拼接、时间合成建立独立处理身份与来源链，不能冒充供应商产品；年度压实只改变表示。
5. **性能基准：** 测量 chunk、压缩、段数、IO、内存和恢复成本后再加并发；不承诺通用数值 Zarr 达到旧 B0 JPEG 存储比。

这些扩展不影响当前主影像产品的物理隔离，但“全部附件、任意转换、单个年度 Zarr、所有产品线上验收”仍不是当前完成状态。
