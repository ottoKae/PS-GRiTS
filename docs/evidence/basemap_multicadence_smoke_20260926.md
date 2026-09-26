# 季度真实下载与半年/年度账户目录核查

日期：2026-09-26。目标为验证供应商真正的季度、半年、年度 Mosaic，不用多个月度产品代替。此回执补充此前的 [月度单 Quad 测试](basemap_native_smoke_20260926.md)。

## 结果

| 请求周期 | 当前账户可见 Mosaic 数 | 本轮结论 |
| --- | --- | --- |
| 季度 | 42 | **真实下载、独立 Zarr＋Parquet、完整校验和复用通过** |
| 半年 | 0 | 当前账户目录未提供，未进行真实下载，不能声称测试通过 |
| 年度合成 | 0 | 当前账户目录未提供，未进行真实下载，不能声称测试通过 |

完整枚举 `/basemaps/v1/series/` 与 `/basemaps/v1/mosaics/`，未使用日期或 AOI 过滤，因此不是只查 W16 或最近一年。Series 1 页共 3 项；Mosaic 6 页，条数为 50、50、50、50、50、36，末页 `_next` 为空，合计 286。元数据再次查询确认结果一致，并保存无凭据、无 API 链接的分页轨迹。

三个可见系列为 Global Monthly、Global Quarterly、PS Monthly Sen2_normalized_analytic Partner Plan。Mosaic 实际 interval 只有 `1 mon`（244 项）与 `3 mons`（42 项）；独立只读复核确认 ID 唯一、时间有效，且无半年/年度名称或长时间范围候选。该结果只描述当前账户可见目录，不能推断 Planet 所有客户均无其他产品。

### 再次交叉复核：2026-09-26 05:27 UTC

本次为只读目录请求，未新增影像下载：

| 独立复核方法 | 结果 |
| --- | --- |
| 将全 Mosaic 查询改为 `_page_size=100` | 100＋100＋86；末页无 next；286 个 ID 与第一次完全一致 |
| 分别查询三个 `/series/{id}/mosaics/` | Global Monthly 128；Global Quarterly 42；Partner Plan 116 |
| 比较系列并集与全 Mosaic | 两者均为同一组 286 个 ID；无遗漏或额外独立 Mosaic |
| 以官方历史半年产品名称精确查询 | `planet_medres_normalized_analytic_2015-12_2016-05_mosaic` 返回 0 |
| 检查客户端过滤条件 | 未使用 AOI、bbox、日期或本地周期筛选 |

因此未发现位置筛选、分页或本地周期解析导致的漏检。仍不能确定产品缺失是账户授权/订阅配置、历史目录变化还是其他服务端因素；没有取得对应产品的明确权限拒绝证据。结论应写为“**当前 Key 的目录没有返回半年、年度合成产品**”，不能写成“Planet 没有这些产品”。原始无凭据结果保存在 `.tmp/basemap_multicadence_20260926/catalog_crosscheck.json`。

## 季度下载事实

| 项目 | 实际值 |
| --- | --- |
| 名称 | `global_quarterly_2026q1_mosaic` |
| Mosaic ID | `031ecdde-47b6-4637-89dd-48544e2f606c` |
| Quad | `572-1019`，同此前 W16 月度测试 |
| 原始 interval | `3 mons` |
| first/last_acquired | `2026-01-01T00:00:00.000Z` / `2026-04-01T00:00:00.000Z`，原值保留 |
| 实际栅格 | 4096×4096，4×uint8，RGBA，EPSG:3857 |
| 接收 | 21,777,686 bytes，20.769 MiB，一次成功尝试 |
| 源 SHA256 | `7a3dfb425d4733da20b47e980da4a58de2ef9027aea0335ddb820c5e02e66617` |
| 季度 Plan ID | `d83e287e9b66d9cc57a0061ee024e534832a1510e4f6ec1d37e1f3ba2a13b9a5` |
| 季度 Product ID | `63986654dc6ab3f17e0ed8726ac2aef7d906026dbf911965764aaf48add65bdd` |
| 季度 Representation ID | `539431b56c4698623b41bc6f5a3a6a8926b35d033bf68821e2212a6e54bfa359` |
| 本计划上限 | 总预算 256 MiB，单文件 128 MiB，最低磁盘余量 10 GiB |

季度产品写入此前月度测试的**同一个归档根** `.tmp/basemap_smoke_20260926/archive`。两者 Quad、grid、band schema 相同，仍保持不同 Product ID、Representation ID 和 Zarr 路径：

```text
月度 cubes/90d06fa2e3e54c2c/6ab18a00eac0d1c05678/dd03ed9f8a8e2c18/5b112195fb89/014dbeb2da279b49fd503d66196b34f7.zarr
季度 cubes/0411ae134b56c39a/6ab18a00eac0d1c05678/dd03ed9f8a8e2c18/5b112195fb89/539431b56c4698623b41bc6f5a3a6a89.zarr
```

`basemap-verify` 核验两份观测，共 1024 个像元/mask 窗口，结果 `verified=2, corrupt=0`。读取季度返回一份 `(1,4096,4096)` 观测；旧月度 Parquet 快照仍只返回原月度记录，像元核验通过。最新 Parquet 包含两条独立记录，与 SQLite 完全一致。

季度计划重跑结果为 `reused`、接收 0 字节；尝试次数、预算、记录和 Parquet generation 不变。此次未重新下载月度影像，未创建 Orders，未请求独立 UDM2/confidence 附件。

## 半年和年度的解释及后续条件

官方历史 NICFI 产品确实有半年成品，历史覆盖 2015-12 至 2020-08，此后转月度；但本账户当前目录没有这些产品。[NICFI 官方规格](https://assets.planet.com/docs/NICFI_Basemap_Spec_Addendum.pdf)

官方用户指南也列出历史半年系列及具体 Mosaic 名称；过渡期产品的实际范围不一定恰好六个月，应保留原始时间字段。[NICFI User Guide](https://assets.planet.com/docs/NICFI_User_Guide_EN.pdf)

当前官方标准 Mosaic 周期列周、双周、月、季；Global Mosaic 被描述为 Q3 Quarterly Visual。因此“每年更新一份 Global Basemap”不能据此当成全年采集合成。[Mosaics 官方说明](https://docs.planet.com/data/imagery/mosaics/)

要继续半年/年度真实下载，需要账户可访问的对应 series/Mosaic，或一个已知且获授权的 Mosaic ID。客户端不能通过设置 6/12 个月查询窗口生成供应商原本未提供的成品，也不能把未找到产品记录为“代码下载失败”或“测试成功”。

## 本地证据与复验

目录与验收结果：

```text
.tmp/basemap_multicadence_20260926/inventory.json
.tmp/basemap_multicadence_20260926/inventory_summary.json
.tmp/basemap_multicadence_20260926/catalog_crosscheck.json
.tmp/basemap_multicadence_20260926/result.json
.tmp/basemap_multicadence_20260926/verify.json
.tmp/basemap_multicadence_20260926/quarterly_preview.png
.tmp/basemap_smoke_20260926/archive/index/bb18d0608042caeaca667e36/observations.parquet
```

本地复验不下载：

```powershell
.\.venv\Scripts\python.exe .tmp\basemap_multicadence_20260926\verify_multicadence.py
.\.venv\Scripts\python.exe .tmp\basemap_smoke_20260926\verify_smoke.py
```

月度验收脚本已固定原始月度快照，可在归档增加季度后继续验证旧数据。影像与运行数据均在 Git 忽略目录中；此文仅保存紧凑执行证据。本轮未修改产品管线代码。
