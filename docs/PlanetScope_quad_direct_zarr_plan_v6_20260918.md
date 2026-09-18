# PS-GRiTS v6：完整 Quad 直取、跨月并发、增量 Zarr

## 经账户实测的 API 约束

W16/007360 的三个 Global Monthly mosaic（2025-12、2026-01、2026-02）及同一 Quad `572-1019` 被放入一个 Basemap Orders 请求。Planet 返回 HTTP 400：`Only one input basemap product is allowed per order. Received 3`。请求没有生成 order ID。由此，v5 中“多个不同月份的 Basemap 产品共用一个 Orders 请求”的核心假设在此 API 上不成立，不能继续自动重试。

Planet [Basemaps API](https://docs.planet.com/develop/apis/basemaps/)提供每个 `(mosaic_id, quad_id)` 的完整影像 GeoTIFF 链接；[Orders Sources](https://docs.planet.com/develop/apis/orders/sources/)展示单个 Basemap 产品的 Orders 请求。此处按实际 400 响应确定执行方式，不把 Scenes 的多产品能力推断到 Basemap Orders。

## 修订后的单一主流程

1. `catalog` 冻结月份与 AOI；`quad-plan` 以 AOI 查 Quad，并按 `(mosaic_id, quad_id)` 去重，保留每个样地的成员关系。多个样地共享同一 Quad-month 只获取一次。
2. `quad-fetch` 把多个月份作为**本地批次**并发直取完整影像 Quad。它不创建 Planet Orders，也不使用云端 clip。默认两个并发流、单资产压缩输入上限 512 MiB；以首批实测 RSS 和吞吐调整。
3. 每个 GeoTIFF 经 `MemoryFile` 在内存中解码，按原生 CRS、仿射变换和波段布局写入无损 Zarr。保留数据与掩膜的逐窗口校验哈希、源 SHA-256、源头部、样地归属及完成回执；不保留新 TIFF。不同月份增量填充年度时间槽，变更源保存为独立版本。
4. `quad-audit` 在研究 polygon 内核查影像覆盖，`quad-verify` 重读 Zarr 校验像元。**Basemaps 直取的 Quad 元数据链接只提供影像，不提供独立 UDM2**；没有 UDM2 的月份云量写为空，状态为 `missing_image_or_udm2`，不能填 0。
5. 若必须得到 UDM2 与来源附件，对选定月份另建**每单一个 mosaic**的 `quad-run` Orders 计划；已直取的同源影像可按 SHA-256 复用。不能把这种按月附件订单称作多月共单，也不能把未获得的 UDM2 云量推断为清晰。

## W16 第一批验证

试点脚本 `tooling/diagnostics/w16_quad_pipeline_20260918/run_w16_quad_pilot.ps1` 使用既有 128 月 catalog 快照，只选 2025-12 至 2026-02 的三个 Quad-month，默认输出至 `D:\PlanetScope_plot_validation\W16_007360_quad_zarr`。旧的多月 Orders 400 回执留在 `orders/` 作为失败证据；直取的状态写在 `direct/`。重新规划会跳过已完成直取影像，但保留样地成员记录。

代码及模拟 API 测试已验证两个月直取、无新 TIFF、断点重用和 Zarr 像元完整性。旧 W16 裁剪订单只验证过内存转存，不能证明完整 Quad 的真实传输速度。真实 W16 直取仍需在可读取 `PL_API_KEY` 的进程中运行，并记录下载字节、耗时、峰值内存、原始 CRS 与质量缺口后，才扩大时间跨度或样地数。
