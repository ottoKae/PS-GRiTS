# PSScene 本地实现与验收回执

日期：2026-09-21

范围：`scenes_tiff_parquet_implementation.md` 第 11 节前三阶段

结论：通过本地实现验收，可以准备独立的 8–16 Scene 真实 canary；本回执生成时尚未提交真实 Planet Scenes 订单。随后完成的 8 景真实执行见 `scenes_canary_execution_20260921.md`。

## 已实现

- 默认产品为 `PSScene / analytic_8b_sr_udm2`，必需角色是 8 波段 SR、UDM2、XML 和 item JSON；当前仅开放 `full_scene`。
- `scene-plan` 冻结候选快照、计划级选景、输入哈希、产品配置、累计接收预算、单资产上限和磁盘余量。
- `scene-fetch` 每次选择下一批未完成 Scene，预览不下单；显式执行后复用同一 request/submission/order，等待超时或签名链接失效不重复 POST。
- 交付响应体写入 `.part`，下载过程中计算 SHA256；成功后按内容寻址发布原始 TIFF/XML/JSON。失败、中断和重试字节保留在计划级持久预算账本中。
- SQLite 保存运行状态；Parquet 发布 archive 范围的固定 generation。计划 A/B 可共享同一对象，但选景、窗口计数和完成率互不覆盖。
- `transform` 固定为 `affine_a_b_c_d_e_f`；`grid_id`、Parquet、ROI 定位和 image–UDM2 配对使用同一解释。
- 读取接口支持原生窗口与显式目标格网时序；质量表分开记录 `image_committed`、`image_integrity_status`、`udm2_present`、`udm_version` 和三个像元分母。
- 已接入 `scene-plan`、`scene-fetch`、`scene-status`、`scene-index`、`scene-verify`、`scene-preview` 和 `scene-audit`。

## 验收结果

在仓库虚拟环境 Python 3.14.2 中运行：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tooling\check_pipeline.py
.\.venv\Scripts\psgrits.exe --help
.\.venv\Scripts\psgrits.exe scene-plan --help
```

结果：

- 最终回归为 23/23 单元与契约测试通过；新增真实运行暴露的 Python 3.14 重定向和带内环研究地块测试。
- 原有 Basemap/B0 离线流水线检查通过。
- CLI 可发现全部七个 Scenes 命令，`scene-plan` 参数解析通过。

本次环境版本：NumPy 2.5.3、PyArrow 25.0.1、PyProj 3.8.0、Rasterio 1.5.1、Shapely 2.1.2、Pillow 12.3.0。

Scenes 测试覆盖：同候选双计划隔离、共享对象、逐批续跑、四角色原子提交、请求/提交/order 分层留档、原子提交认领、未知 POST、等待超时、签名链接刷新、已知/未知长度预算边界、失败重试记账、跨进程预算恢复、磁盘余量阻断、真实本地 HTTP 响应流写 `.part`、不同计划预算隔离、完整 affine 往返、ROI 像元一致、质量分母与独立状态字段、快照固定读取及对象校验。

最终回归的测试数据位于 `D:\Project\claude-demo\.tmp\tests\PS-GRiTS\scenes-canary-final`，属于可删除的本地测试产物，不是生产归档。

## 尚未验收

- Planet 账户对 `analytic_8b_sr_udm2` 的真实权限与历史可用性。
- 真实 Orders manifest 的全部路径和 annotation 变体。
- 真实 8–16 Scene 的文件体积、服务端处理时间、传输吞吐与样地有效覆盖。
- `clip` 交付；当前命令明确拒绝该模式。

本地验收阶段规定：真实 canary 必须另外冻结 Scene 清单、输出根、累计接收预算、单资产上限和磁盘余量，并先运行不带 `--execute` 的 `scene-fetch`。后续 8 景执行遵守了该边界，结果另见 `scenes_canary_execution_20260921.md`；本回执本身仍只证明本地阶段。
