# W16 007360 旧裁剪交付的离线核查（2026-09-18）

这些结果使用用户已下载的 **单月裁剪**订单；它们验证新写入器处理真实 W16 像元与历史质量层的能力，**不能被登记为完整 Quad 已获取**。本次没有提交 Planet 订单，也没有下载新的栅格。

- 已发现 76 个旧 `downloads/<order_id>` 目录；旧质量审计从中识别 75 个 verified Basemap 订单，结果见 [monthly_quality_current_verified.csv](monthly_quality_current_verified.csv)。该表只是当前完成订单快照，不代表 2016–2026 的 128 个月已全部获取。
- 75 行中，9 行状态为 `audited`，66 行为 `missing_image_or_udm2`。后者不能解释为 0% 云量，其中部分历史订单交付了旧版 UDM 而非 UDM2。
- 2026-01 的研究 polygon 内 `cloud_fraction=0`，`cloud_shadow_fraction=0.688466`，说明“零云”不等于无阴影。
- 用户指定的 `f9debfee-1122-42ad-b2ce-5814c3e7be61` 是 2020-12，交付了 `572-1019_ortho_udm_clip.tif`。其 [内存写入测试报告](../w16_007360_20260918_legacy_udm_smoke/offline_smoke_report.json) 明确记录 `quality_schema=legacy_udm_not_udm2`，不套用 UDM2 波段云量解释。
- 2026-01 的 [UDM2 测试报告](../w16_007360_20260918_legacy_smoke/offline_smoke_report.json) 记录 image、UDM2 和 provenance 三类源文件的供应方 SHA-256 核对及 104 个波段/掩膜窗口的 Zarr 读回。两个测试目录均未生成新 TIFF。

新流程的真实完整 Quad、多月共单与云量表需通过有 `PL_API_KEY` 的 PowerShell 会话运行 [W16 试点脚本](../../tooling/diagnostics/w16_quad_pipeline_20260918/run_w16_quad_pilot.ps1)。运行后，结果位于独立的 `W16_007360_quad_zarr` 根目录，不与旧裁剪交付混用。
