# B0 Smonth 执行证据

2026-09-20 按 [生产计划](../b0_production_plan.md)完成 P0–P4 已记载的离线实施，并获取 64 份 P5a Planet Quad-month 直接写入 B0；新增持久 TIFF 为 0，旧生产库未修改。**当前阶段状态为 `data_verified_local_guards_passed_promotion_blocked_historical_budget_unknown`：数据、逐来源状态和本地补验收已完成，但原始在线累计预算没有持久回执，不能自动晋级。** 这项限制不通过重新解释成功字节来消除。

**本次继续完成了历史结案和 P5b 批次冻结，没有重新执行 P5a 测试或发起 Planet 下载。** [历史偏差处置决定](../decisions/p5a_historical_budget_disposition.md)现为 `accepted`；原 P5a `promotion_eligible=false` 和历史预算未知记录保持不变。P5b 执行仍须针对已冻结清单、预算和输出根独立批准。

## 冻结结论

- 布局：年度 12 槽 `(time,y,x)`；inner chunk `(1,512,512)`；每个数组的完整 Quad-month 为一个 shard（Smonth）；Morton 写序；shard index 位于尾部。
- 读取基准最终配置：Zarr `FusedCodecPipeline`，并发 1，范围合并 gap 1 MiB、上限 16 MiB；所有年度 store 共享一个进程级 64 MiB shard-index LRU。初次摘要保留了生产入口待核验项；后续共享缓存接入及既有 pipeline 检查已记录在[计划第 10.1 节](../b0_production_plan.md#101-本次核对结果与补齐范围)。本次同步其已完成状态，不声称重新做了性能或全入口独立验收；后续批次保存实际有效配置。
- 修订：年度元数据和已提交对象不可变，未提交月份允许补写；同月新来源写入独立稀疏 revision store，SQLite 活动指针切换，不复制全年或覆盖旧月份。
- 冻结配置中的 `config_sha256`：`d174f6a277a0d6fb85593b69b465e53b77a0a2c1d96e7368a8e3c4ef42ec3172`（配置标识，不是包含该字段后的文件字节哈希）。

## 8 份布局选择

| 布局 | bytes | files |
| --- | ---: | ---: |
| 未分片 B0 | 73,747,393 | 3,350 |
| S1024 | 73,831,261 | 922 |
| S2048 | 73,829,575 | 310 |
| Smonth | 73,828,999 | 166 |

标准读取器下 Smonth 的 `256×256` p50/B0 为 1.326，超过预设 1.25 门槛；其余任务通过。P2.5 加入共享且严格有界的索引缓存后，五轮结果全部通过：`256/512/1024` p50 比值为 1.221/1.051/1.049，模型批次为 1.072。索引物理读取由每轮 2,160 次降为 32 次；缓存驻留 26,752 B。

按全量目录预算，Smonth 预计有 206,608 个数据 shard；加当前定义的元数据与回执后约 292,281 个持久对象。1%/5%/10% 月级修订情景仍低于计划的 50 万目标。该值是按已盘点目录计算的预算，不是全量落盘实测。

## 48 份确认

确认集覆盖 4 个 Quad、36 个不同月份。两种布局各完整检查 **6,241,124,352** 个波段/掩膜值，差异均为 0。

| 布局 | bytes | files | 相对未分片 B0 |
| --- | ---: | ---: | ---: |
| 未分片 B0 | 588,708,902 | 23,896 | 1.0000 |
| Smonth | 589,127,912 | 552 | 1.0007 |

五个独立进程轮次的 Smonth/B0 延迟比：

| 任务 | p50 | p95 | 门槛 |
| --- | ---: | ---: | --- |
| RGBA 256² | 1.104 | 1.023 | 通过 |
| RGBA 512² | 1.063 | 1.060 | 通过 |
| RGBA 1024² | 1.062 | 1.117 | 通过 |
| 16×RGB 256² | 1.158 | 1.218 | 通过 |
| 12 月 NTCHW，Quad `573-1024` | 1.101 | 1.178 | 通过 |
| 32 月 NTCHW，Quad `572-1019` | 1.078 | 1.322 | 通过 |

冻结门槛为 p50 ≤ 1.25、p95 ≤ 1.50。Smonth 每轮 payload 读取约 1.88 GB，B0 约 0.83 GB；Smonth 依靠更少的文件/范围请求取得相近延迟。约 2.27 倍是应用层载荷读取量比，不等于 HDD 物理读量；在后续批次记录实际延迟、吞吐与缓存命中，不据此保证全库性能。

确认集缓存路径另检查 301,989,888 个值，差异为 0；8,928 个 RGB JPEG inner chunk 的编码哈希和 shard-index CRC 全部通过。SQL 点定位每次一条查询，表示、活动指针和 store 三张表均使用索引，`EXPLAIN QUERY PLAN` 无表扫描。

## 生命周期与工具接入

- 在 `after_stage_write`、`after_verify`、`after_publish`、`after_sql_commit` 四个真实 writer 故障点中断后，使用同一根目录重跑均恢复成功；无残留 staging。
- 初次合成来源字节修订保持解码像元不变，只证明来源身份与提交版本隔离。后续本地补验收增加了真实像元变化修订和合法不同 JPEGTables 跨月来源，回执 `p5a_supplemental_report.json` 中的 `changed_pixel_revision`、`different_jpeg_tables` 均通过；活动版本预览随变像元修订测试验证。这些是合成边界证据，不宣称 64 份真实来源包含多种 JPEG 表。
- `quad-fetch --format zarr` 现在默认 `--zarr-layout b0`；本地伪 HTTP 验收显示首次提交成功、重跑复用、像元差异 0、本地 TIFF 0 个。旧布局可显式选择 `--zarr-layout legacy`。
- `quad-status`、`quad-verify`、`quad-audit` 和 `tooling/preview_zarr.py` 已有 B0 读取接入。`preview_zarr.py --store` 显示指定物理版本；后续增加的 `--resolve-active` 通过 SQLite 选活动表示，预览附带 representation 标记，无拉伸预览保持 RGBA 原值。初次摘要中的质量字段待补项现已完成，补验收回执 `quality_fields` 通过；`image_committed`、`image_integrity_status`、`udm2_present`、`quality_reason` 与原合并状态共同输出。无 UDM2 时云量仍未知，不代表影像缺失。
- Windows 路径恰好达到 260 字符时曾触发原子元数据写入失败；writer 现在在写入前拒绝过深的归档根目录。失败试验保留为边界证据。

## 本机证据位置

- 8 份布局、五轮基准和冻结配置：`D:\PlanetScope_plot_validation\PSGRiTS_zarr_ab\b0_sharding_20260920_v3\`
- 48 份确认、长时序基准和 SQL/像元审计：`D:\PlanetScope_plot_validation\PSGRiTS_zarr_ab\b0_sharding_confirm_48_20260920_v1\`
- 故障恢复与修订：`D:\PlanetScope_plot_validation\PSB0_lifecycle_v2\lifecycle_report.json`
- 无 TIFF 接入验收：`D:\PlanetScope_plot_validation\PSB0_direct_local_v3\acceptance.json`

## P5a 在线 canary

冻结的 **64 份**清单已下载并完成现有校验：覆盖 30 个 Quad、10 个 Mosaic，并按 2016、2017 切换期、2018–2020、2021–2023、2024–2026 分层；11 份为非满覆盖 Quad，最低覆盖率 8.8%。计划位于 `D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\plan\quad_plan.json`。LF 规范化文本 SHA256 为 `dd274fedbed46694d647311bb4b550893831e3d863a284932b84d38eeb46e29a`；CRLF 原文件字节 SHA256 为 `708ad0b3b7b47ad91040afa608d9f97c83d87259c0cf79030be51b482374e611`。保留冻结文件，状态另记执行报告。

**原运行的历史限制：** 原命令设置了单资产 64 MiB；4 GiB 来自 64×64 MiB 的计划推算。原在线运行时的实现没有跨失败、重试、重跑的持久累计预算，B0 分支当时也没有应用至少 100 GiB 磁盘余量检查，未知长度流可能在检查前多读一块。后续护栏实现与本地补验收不补回原运行的接收记录；资源回执仍为 `historical_online_budget_known=false`。以下成功来源字节只能作为下界，既不能证明符合 4 GiB 预算，也不能证明已超预算。

- 成功来源字节共 734,959,023 B；不是包含失败/重试的累计接收量。B0 归档在验收时共 527,370,817 B（502.94 MiB），含 SQLite、来源记录和校验报告。
- 归档共有 1,541 个文件；持久 TIFF 0 个，`.part`、`.tmp` 和 staging 残留 0 个。`locks/` 中的一字节文件是 Windows 文件锁载体，不是未完成任务。
- 64/64 个表示通过既有 `quad-verify`，损坏项 0；写入时共复核 6,777,995,264 个值（RGBA 加四 masks），差异为 0。初次摘要把后续阶段验收列为待办；现已生成独立阶段报告，64 行均为 `passed`，并关联既有写入/完整性证据。此处同步其完成状态，不把只读核对报告称为再次与原始 TIFF 比较。
- 46 份为 4096×4096，18 份为 2048×2048；全部为 EPSG:3857、JPEG、band-interleaved、512×512 内块，发现 1 类 JPEGTables signature。
- 完整性报告：`D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\archive\qa\pixel_integrity.json`。

这些结果支持已下载来源的 B0 像元一致性，不覆盖未来未知编码类型。已在本地完成所列资源护栏、变像元修订、不同 JPEG 表、活动版本预览和质量字段补验收；补验收回执记录网络请求 0。阶段报告满足 `expected=64, passed=64, blocked=failed=pending=0`，唯一自动晋级阻断是 `historical_online_budget_unknown`，`promotion_eligible=false` 保持不变。技术补验收循环结束；历史处置决定生效后，后续批次可独立报批，原报告不变。P5b 按去重来源累计至 1,000 份，累计起点、新增范围和预算须分别冻结，不默认新增 1,000 份。

补验收与阶段回执：

- `D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\archive\qa\p5a_supplemental_report.json`
- `D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\archive\qa\resource_guard_report.json`
- `D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\archive\qa\canary_sources.csv`
- `D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\archive\qa\canary_stage_report.json`

## P5b 冻结与后续完成

- 去重累计起点 `N0=112`：64 份 P5a 合格来源加 48 份互不重叠的布局确认来源。旧 component 级记录未按 B0/Smonth 合格来源计数。
- 累计目标 1,000，新增冻结 888 份；`source_inventory.csv` 恰有 1,000 行且来源键唯一。
- 新增接收硬预算为 59,592,671,232 B（55.5 GiB），按单资产 64 MiB 计算；预计成功来源约 13.66–19.32 GB，仅作容量参考。
- 888 份组成 28 个本地批次，首批 32 份，保守占用最多 2 GiB。执行参数固定为 `workers=1`、`max_asset_mib=64`、`min_free_gib=100`、`format=zarr`、`zarr_layout=b0`。
- 独立输出根固定为 `D:\PlanetScope_plot_validation\PSB0_p5b_1000_20260920\archive`；持久预算账本将位于该根的 `resource_budget.sqlite`。批准前该阶段不创建账本，也不接收来源字节。
- 冻结计划身份为 `befabd458873f313a2d7de8473542100256dc3fa016d6e56a265ad4a281deedc`。清单、Quad 计划、预算和实际源码/依赖快照位于 `tooling/diagnostics/zarr_ab/p5b_20260920/freeze/`。
- 冻结时状态为 `frozen_pending_execution_approval`。冻结动作本身不追认旧 P5a 预算合规，也不等同于批准新增接收。

项目负责人随后于 `2026-09-20T22:33:44.4636357+08:00` 明确批准上述冻结计划：先执行并验收首批 32 份，通过后在同一 55.5 GiB 持久预算和账本下继续，最多达到累计 1,000 份。批准回执为 `tooling/diagnostics/zarr_ab/p5b_20260920/freeze/execution_approval.json`；它绑定计划身份、文件摘要、预算和输出根，不追认旧 P5a 预算合规。

P5b 随后完成：首批 32/32 通过后继续至新增 888/888 全部提交和验证，累计合格来源为 1,000。最终累计接收 10,775,441,164 B，归档 7,793,851,857 B，持久 TIFF 为 0；详细状态、资源量和证据摘要见 [P5b 完成回执](p5b_execution_20260921.md)。
