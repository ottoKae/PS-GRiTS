# Scenes 格网准入、双输出与下游基础执行记录

日期：2026-09-26。**代码与离线验收完成；真实多日期 Scenes 的派生、配准、性能和分类精度尚未验收。** 本记录接续 [P0/P1 最小闭环回执](scenes_cube_execution_20260926.md)。代码修改遵循 Ponytail，复用现有下载、归档与空间处理依赖；没有新增运行依赖，没有向 Planet 提交真实订单。

以上为当日离线实施阶段的历史状态。随后已完成 DRC 三景真实下载、12 切片存储/读取验收及本机查询基线，见 [后续真实数据回执](scenes_drc_real_validation_20260926.md)；跨期配准与分类精度仍未验收。

## 输出方式

| 用户选择 | 当前入口 | 保存行为 |
| --- | --- | --- |
| 只下载单景原件 | `scene-fetch` | 保留已验证 TIFF、质量与来源资产，以及原件 SQLite/Parquet |
| 下载时保留两种成果 | `scene-fetch --cube-output ...` | 同一命令先提交本批 TIFF，再生成独立格网 Zarr/SQLite/Parquet |
| 下载与格网化分别执行 | `scene-cube-plan → scene-cube-build` | 从已有已验证原件建库；派生步骤不需要 token、不重复下载 |

TIFF 是可追溯来源，三条路径均不自动删除它。双输出是两个可恢复阶段，不是一个跨网络和两个归档的原子事务。Zarr 失败保留 TIFF；相同参数重试先恢复本批。原件与派生根目录必须互不嵌套。命令示例、每批预算与快照语义见 [运行指南](../scenes_cube_usage.md)。

## 已完成的增量

- **E1 区域格网准入：** schema 2 冻结用途、适用域及归属合同；核验完整 AOI 的 UTM 经度带、半球、纬度界限和日期线。未实现路由的 Norway/Svalbard 例外区域拒绝。手填 Basemap 引用不能冒充已验证 Quad；专用参数从实际 archive 复制完整格网。旧 schema 1 沿用旧合同。
- **下载后自动建库：** 分别冻结完整建库 Scene 集合与缺失下载子集，核验 observation 集合并冻结源快照；工作流状态带内容哈希和锁。依赖、源计划、格网、目录、最低派生预算及磁盘预检在下单前执行；读取实际 TIFF 后才得到完整派生估算。恢复可复用 SHA、尺寸和供应商证据一致的已下载资产，冲突 manifest 明确报错。
- **E3a 按需邻域：** `CubeReader.read_neighborhood()` 只拼接可证明同产品、UTM 家族和来源观测的邻居，返回核心窗口及缺邻居状态。缺邻居保持无效/未知，不跨日期填补，不自动跨带 warp。
- **E3b 面积基础：** `area_weights()` 对有限窗口计算 AOI/像元交叠及 WGS84 椭球面积；`summarize_class_areas()` 区分有效类别 0、未知覆盖和未分类有效区域。完整 AOI 分母保留，输入像元与加密顶点有上限；不实现统计误差校正面积估计。
- **E4 的互操作子项：** Xarray 2026.7.0 独立回读合成 SR8 单 store，校验原始 DN、合法零值、mask/UDM、像元中心坐标和 UTC；分别覆盖 `decode_cf=False/True`。质量需调用方显式应用；此项不代表完整 CF/GeoZarr 符合性或反射率转换。

有限投影尺度采样不等于整个区域误差上界；AOI 的 pyproj 操作记录不等于 GDAL 实际来源 warp 操作认证。面积函数是有界地块参考实现，不能用微小样本推断大区域速度。

## 回归结果

| 检查 | 实际结果 |
| --- | --- |
| 全量 `unittest discover`，含可选 Xarray 验证 | **106 项通过**，92.459 秒 |
| `tooling/check_pipeline.py` | 原有管线检查通过 |
| `git diff --check` | 通过；仅有 Git 的 CRLF 转换提示 |
| `scene-fetch --help` | 新参数与运行指南一致 |

Xarray/Pandas 只装在本机忽略目录 `.tmp/cube_interop_deps`，没有修改项目运行依赖。复现本次含 Xarray 的测试时，需先有该可选目录（当时使用 Xarray 2026.7.0、Pandas 3.0.6），或在测试环境安装 Xarray；缺少 Xarray 时只有该互操作测试会跳过。主测试命令如下：

```powershell
$previousTestPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Resolve-Path '.tmp\cube_interop_deps').Path + [IO.Path]::PathSeparator + $env:PYTHONPATH
    & .\.venv\Scripts\python.exe -W ignore::PendingDeprecationWarning -m unittest discover -s tests -q
    if ($LASTEXITCODE -ne 0) { throw 'Scenes regression tests failed' }
} finally {
    $env:PYTHONPATH = $previousTestPath
}
& .\.venv\Scripts\python.exe -W ignore::PendingDeprecationWarning tooling/check_pipeline.py
```

最初通过标准输入启动 Python 跑全套，Windows multiprocessing 子进程无法重新打开 `<stdin>`，导致锁释放测试失败；改用上面的标准模块入口解决启动问题，再补入混合批次恢复等回归后，最终 106 项全部通过。通过的最终运行只有测试用无地理参考 TIFF 的 Rasterio 提示，以及 Zarr 对 `metadata.json` 来源 sidecar 的非数组提示。

增量测试覆盖错带/半球、AOI 越界、伪 Quad 引用、旧合同、来源子集、preview 不下单、两批衔接、中断下载复用、建库失败恢复、未知 POST 结果拒绝重复下单、最低预算和不相交格网前置拒绝；邻域则覆盖缺邻居、跨区/错观测排除、未知质量和预算。面积测试含孔洞、部分覆盖、分块一致、3857 面积尺度、UTM 椭球面积、合法零类以及被掩蔽的有效性。

最终复审另发现并修复混合批次会把已有 TIFF 再次纳入订单的问题。新增回归先独立下载 scene-1，再为 scene-1/scene-2 建库，模拟订单序列严格为 `[['scene-1'], ['scene-2']]`；第二单中断后恢复不增加订单，也不重复下载 scene-1。全部原件已存在时不创建 Planet 客户端。另验证没有下载子集字段的旧 checkpoint 在部分观测已提交后仍保持原订单身份。

## 保留的端到端离线样本

本机目录：`PS-GRiTS/.tmp/scenes_grid_workflow_6hzx14rm/`；机器回执 `report.json`。数据为测试生成的两景 SR8 TIFF/UDM，Orders 传输为本地模拟，**不是 Planet 下载数据**。该目录被 Git 忽略，供本机复查。

| 项目 | 结果 |
| --- | --- |
| 原件目录 | `receiver/source/` |
| 派生目录 | `cube/` |
| 目标 | EPSG:32617，3 m；测试 tile 32×32、chunk 16×16 |
| 预览 | 没有创建 cube，没有提交模拟订单 |
| 两批执行 | 每批 1 景；最终保留 2 份影像 TIFF 及对应质量/来源资产，生成 2 个独立 Zarr store |
| 完整核验 | 通过 |
| 再次执行 | 新增模拟 POST 0、新下载 0 |
| 同日时序与邻域 | 两个独立 observation；1 波段、halo=2，返回 `(2,1,36,36)`，核心 `(2,2,32,32)` |
| 派生快照 | `04156a95f991b69275d1b79d516f8dd96ca036f2e8288ceee555250307f1d95d` |
| 网络行为 | 真实 Planet 请求/订单均为 0；两批共 2 次本地模拟 POST |

测试 tile 尺寸用于缩短验证，不替代默认 2048² / chunk 512² 的实际性能验收。

## 仍待完成

历史原件路径 `local-data/PSScene_canary_W16_007360_20260921` 当前不存在，尚未取得新的真实归档位置。因此 E2 真实多日期配准、真实派生与查询性能尚不能执行；SR4/Visual 也仍需独立验收。本轮未重新订购历史 8 景。

全球分带路由/跨日期线、跨区唯一归属认证、时间合成、分类模型及独立精度评价、统计误差校正面积和完整 CF/GeoZarr 符合性不在已完成声明中。当前成果是可运行并通过离线验证的数据基础，下一步应先定位真实归档，按 [设计中的验收顺序](../scenes_gridded_zarr_design.md#111-已完成基线与下一轮顺序) 补真实数据证据。
