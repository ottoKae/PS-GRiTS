# PSScene 8 景真实 canary 执行回执

日期：2026-09-21

基线提交：`be70812` 加本轮未提交的 Scenes 实现

结论：真实订单、原始文件归档、Parquet 快照、文件复验、样地 UDM2 审计和预览均通过。

## 冻结范围

- 地块：`W16_007360`
- 时间：2025-12-01 至 2026-02-28，覆盖 2026-01 参考事件
- 候选：156 景，均报告 SR8＋UDM2 可用并具有下载权限
- 选景：按三个自然月等距确定 8 景，不设置云量阈值
- 产品：`PSScene / analytic_8b_sr_udm2`
- 交付：完整 Scene；8 波段 SR TIFF＋UDM2 TIFF＋XML＋item JSON
- 输出根：`D:\PlanetScope_plot_validation\PSScene_canary_W16_007360_20260921`
- `plan_id`：`8a26093cdcd83cca897a`
- 累计接收预算：16 GiB
- 单资产上限：2 GiB
- 最低磁盘余量：500 GiB

先运行了不带 `--execute` 的预览，确认 8 个唯一 scene ID 和 `request_hash`，随后才执行同一冻结计划。

## 真实订单与恢复

- `request_hash`：`e6f97df14305f4980a38ea9954e356c74ca309919abb40762816634ec56e020d`
- `submission_id`：`86e8ae8b40f94b4fb2769893a85b51ef`
- Planet `order_id`：`adea98bd-b2c9-4046-9bfb-d06fd94a20bc`
- 服务端最终状态：`success`
- 本地最终状态：`verified`

服务端完成后，首次读取 manifest 时暴露了 Python 3.14 的重定向兼容错误：`Request.remove_unredirected_header` 不存在。失败发生在响应体读取前，预算消耗为零。修复改为使用 `Request.remove_header`，它同时清理普通和 unredirected 认证头；新增重定向测试后，从已有 order 恢复，未再次 POST。

## 结果

| 指标 | 结果 |
| --- | ---: |
| 选定 / 已提交 observation | 8 / 8 |
| 归档资产 | 32 |
| 对象数（含 manifest） | 33 |
| 接收字节 | 6,451,018,520 B（约 6.01 GiB） |
| 剩余预算 | 10,728,850,664 B（约 9.99 GiB） |
| 接收尝试 | 33 committed；0 failed；0 blocked；0 active |
| 实际传输阶段 | 约 776 秒 |
| 文件复验 | 32 verified；0 corrupt |
| 最终 Parquet generation | `20260921T033157Z_a940f636` |

八景在研究地块内的有效覆盖率和 UDM2 分类覆盖率均为 1.0。局部 UDM2 云量结果为：2 景 0.0、6 景 1.0。它也证明 scene 级 `cloud_cover` 不能替代地块局部 UDM2：例如 2025-12-03 的 scene 级云量为 0.98，但研究地块局部云量为 0.0。

机器可读结果：

- `qa/canary_report.json`
- `qa/scene_verify.json`
- `qa/scene_quality.csv`
- `qa/preview_2025-12-15_no_stretch.png`
- `qa/preview_2025-12-15_p2_p98.png`

无拉伸预览使用 SR8 的 RGB 波段 6/4/2，将完整 `uint16` 数据类型范围线性映射到 PNG 的 0–255，不使用百分位拉伸或 gamma，因此画面较暗。`p2-p98` 版本只用于人工查看；两者均不修改原始 TIFF。

## 晋级边界

本次结果支持当前 `full_scene`、SR8＋UDM2 的小批量真实使用。它不验证共享 clip、其他产品 profile、数百景并行吞吐或全部历史年份。扩大下载前应根据本次约 0.7–0.9 GB/景的真实体积和地块局部 UDM2 结果重新冻结场景清单与预算。
