# Scenes 格网时序最小闭环执行记录

日期：2026-09-26。结果：**P0 正确性修复、最小 P1 写入与查询代码已完成，离线验收通过。真实 Planet Scenes 派生验收尚未完成。** 所有代码工作遵循 Ponytail，使用现有 Rasterio/GDAL、NumPy、Zarr、PyArrow、SQLite 与操作系统文件锁，没有新增下载订单或依赖框架。

## 已实现

- 固定区域 UTM 格网；显式 CRS/affine/shape；可从已核验的 Basemap representation 复制精确目标格网。
- 冻结原件快照、实际 TIFF header、角色资产 SHA、采集时间、仪器和处理版本；来源迁移不改变切片身份。
- 每个来源观测×tile 独立 Zarr v3；原始 DN、逐波段有效性、原始 UDM、质量已知和晴空分别保存。同日多景不合并，产品/格网/修订不覆盖。
- 有界来源窗口、最近邻重采样、分块写入；写入前预留磁盘和编码空间，逐块检查输出预算。
- staging 写入、完整物理文件 SHA 与解码窗口核验、目录改名、SQLite 提交、不可变 Parquet 快照和原子 CURRENT 指针。
- 固定快照的点/窗口 reader，Arrow 条件筛选，点按 chunk 合并；读取前核验所请求的物理块。
- 来源七表快照采用同一读事务和可释放的 OS 锁，并校验清单、表哈希、schema、行数、路径与关系。

## 实际执行

最终测试命令：

```powershell
.\.venv\Scripts\python.exe -W ignore::PendingDeprecationWarning -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -W ignore::PendingDeprecationWarning tooling/check_pipeline.py
```

第一条 **81 项测试全部通过**，运行约 38.3 秒。第二条原有管线检查通过：RGBA/mask、历史补入、恢复、修订、校验和、损坏检测、原始 COG 字节及队列取消。运行时只有测试中无地理参考 TIFF 的既有 Rasterio 提示。

新增验收涵盖独立 GDAL 重投影参考、分块接缝、真实有效零值、逐波段 nodata/NaN、内部 mask、UDM 合法分类与未知质量、完整 AOI 分母、UTC 边界、同日多景、冻结来源修订、归档迁移、计划篡改、并发读事务、子进程终止释放锁、改名后未登记恢复、发布失败保留旧快照、磁盘不足中止后重建、索引与块损坏拒绝。

测试实际发现并修复了 Zarr 的运行时配置问题：`write_empty_chunks=True` 不会随数组元数据保存，重新通过 `group[name]` 打开会恢复默认省略全零块。当前写入复用创建时的数组对象，要求所有应有块物理存在；删除全零质量块后，完整核验和请求该块的 reader 均失败。

## 保留的离线命令行样本

样本目录：`PS-GRiTS/.tmp/scenes_cube_smoke_20260926/`，在本机保留，不纳入 Git。样本来自测试生成的两份 6×6、8 波段 uint16 GeoTIFF 和对应 uint8 UDM，**不是 Planet 下载影像**。

| 项目 | 实际结果 |
| --- | --- |
| 命令链 | `scene-cube-plan → scene-cube-build --execute → scene-cube-verify`，并调用 `CubeReader.read_points()` |
| 目标 | EPSG:32617；transform `[3,0,500000,0,-3,1000000]`；6×6；chunk 3×3 |
| 原件计划 | `dff4754c9168f4dbdeeb` |
| 派生计划 | `ec8408ea434a147df1b7a02a137fc3c85f680450232f8e7843f27045b46100c9` |
| 派生快照 | `c10d8f67a588706d35fee261cce41b5a89acff97bb03667eec8209e2c8387c09` |
| 同日观测 | 2 个独立 store、2 条 Parquet 记录，保留精确采集时间 |
| 完整核验 | 索引与账本一致；每个 store 124 个文件及所有解码窗口核验通过 |
| 点读取 | 阴影位置为 `null`；另一位置两景的第 1/8 波段分别为 `4/256`、`104/356`，与生成原件一致 |
| 网络行为 | 0 个 Planet 请求/订单 |

本地 JSON 回执为 `smoke.json` 和 `final_verify.json`。微小合成样本的耗时、压缩后占用不能用作真实场景的性能或压缩率结论。

## 尚未验收

历史原件目录 `local-data/PSScene_canary_W16_007360_20260921` 当前未找到，工作区检索也没有可复用的真实 Scenes 归档；已请求提供移动后的路径。本轮没有重新订购历史 8 景。

真实 SR8 的端到端格网验收、SR4/Visual 独立验收、Xarray/CF/GeoZarr 互操作、较大时序的性能/峰值内存比较、几何配准误差、分类精度、像元面积与统计误差校正仍需后续执行。当前 raw DN 不自动转换反射率；UTM tile 不等于严格等积像元；不支持自动跨 UTM 区或跨日期线拼接。

操作入口见 [运行指南](../scenes_cube_usage.md)，总体合同见 [设计方案](../scenes_gridded_zarr_design.md)。
