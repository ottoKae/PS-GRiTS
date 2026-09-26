# 东部 DRC 历史 Scenes 真实管线验收

日期：2026-09-26。状态：**三景历史 SR8 的真实下载、原件保存、格网存储及读取一致性验收通过。** 数据日期为 2020-09-17 和 2020-11-23。本次验证下载与分析基础设施，不解释近期军事活动，也不据此宣称跨期配准或分类精度通过。

简要机器回执见 [JSON 摘要](scenes_drc_real_validation_20260926.json)。以下范围全部完成；没有将此前 106 项合成/回归测试计入真实数据验收。公开版本隐去精确 AOI 和原 Scene IDs，表中的 `private-scene-*` 是脱敏别名，不可用于检索。原始回执和真实输入仍保留在本地；数值与验收结论未更改。

## 冻结范围

- 样区：东部 DRC 历史植被样区，约 4 km²；精确研究边界仅本地保留。
- 检索窗口：2020-09-01 至 2020-11-30。完整检索返回 138 景，31 景列有 SR8＋UDM2 和下载权限；具体交付仍须下单前检查和实际核验。
- 产品：PSScene `analytic_8b_sr_udm2`，完整景；不裁剪原件。
- 选景：一景不同日期，以及两景同日重叠影像，以覆盖时序与同日索引。
- 接收总上限：3 GiB，含重试；单资产上限 2 GiB；磁盘余量下限 100 GiB。该预算是传输字节上限，不是 Planet 账户配额或货币账单估算。
- 派生：EPSG:32735（UTM 35S），3 m，核心 2048²、chunk 512²、固定原点。AOI 跨公共 tile 交点，以覆盖邻域读取；每批派生预算 4 GiB。
- 原件与派生根：`local-data/drc_east_2020_20260926/raw` 和同级 `cube`；机器回执位于同级 `qa`。
- 源计划：`9114df7d43901dc811b2`；真实配置与冻结候选仅本地保留。公开输入格式见 [合成示例](../../config/example/README.md)，示例不是本次验收的数据。

| Scene | 采集 UTC | 目录 footprint 覆盖 AOI | Scene 级云量 |
| --- | --- | --- | --- |
| `private-scene-1` | 2020-09-17 07:42:41.107610 | 100% | 0 |
| `private-scene-2` | 2020-11-23 08:29:44.339657 | 95.90% | 0.08 |
| `private-scene-3` | 2020-11-23 08:29:46.716999 | 100% | 0.05 |

Footprint 与 scene 级云量只用于选取测试覆盖，不能代替实际有效掩膜和 AOI 局部 UDM 结果。样本为 PSB.SD；目录显示原始 GSD 约 3.9–4.2 m，交付间距 3 m。产品角色定义参照 [Planet 官方产品包](https://docs.planet.com/develop/apis/orders/product_bundles/)。

## 验收顺序

1. 第一景走仅 TIFF 路径，验证原件归档。
2. 用相同三景计划启用 `scene-fetch --cube-output`；三景建库批次包含已有第一景，只应订购剩余两景。
3. `scene-verify`、`scene-audit` 和 `scene-cube-verify`，检查文件 SHA、资产、掩膜和索引。
4. 用独立有界 Rasterio 重投影遍历全部目标像元，比对真实 Zarr 的 DN、band_valid、UDM 和 QA；另做源像元逆映射抽样，以及点/窗口/邻域、UTC 边界、同日多景及 Xarray 窗口检查。
5. 分步派生前缀构建、补齐及重跑；对已完成双输出重跑，核对订单数、接收字节、切片身份与快照。
6. 记录本机首次与重复查询耗时、存储量；不将新建 reader 称为操作系统冷缓存，不推断普遍加速倍数。

当前不以存储一致性替代跨期配准精度、分类精度或统计误差校正面积验收。这些需要独立参考资料。

## 实际结果

两次订单都成功，共提交三景、12 个资产；14 次接收全部 committed，没有失败传输。实际接收 **2757487206 B（2.568 GiB）**，低于 3 GiB 上限。三份完整 SR8 TIFF、三份 UDM、三份 XML 与三份 item JSON 均保留；另外两个对象是交付 manifest。

| 步骤 | 实测结果 |
| --- | --- |
| 仅 TIFF 下载 | 第一景提交 4 个资产，接收 869044734 B；源快照 `20260926T131119Z_2d61311f` |
| 已有＋缺失原件的双输出 | 建库集合三景，下载集合仅两个 11 月 Scene；没有重复订购第一景 |
| 自动建库 | 1 个产品 × 4 个空间 tile × 3 个来源观测 = 12 个独立 Zarr；Parquet 保留精确 UTC 与同日多景 |
| 原件核验 | `scene-verify`：12 资产 SHA 全部通过，损坏 0，三景完整 |
| 派生完整核验 | `scene-cube-verify`：12 store，各 436 个清单内文件及完整解码窗口通过；另有每 store 自身 metadata 文件 |
| 全格网参考比较 | 768 个不重叠 256² 窗口，**50331648 个空间像元**；全部 8 波段 DN、逐波段有效性、UDM、quality_known、clear 一致 |
| 查询语义 | 12 store 的 UTC 半开边界、点/窗口、邻域及缺邻居处理通过；四个格网均保留 11 月 23 日两次观测 |
| Xarray | 12 store 的窗口 raw/默认 CF 解码对照通过；Xarray 2026.7.0 |
| 面积基础 | 12 个抽样核心窗口的分数覆盖、分块相加和面积闭合检查通过；未做土地覆盖面积真值验收 |
| 双输出重复执行 | 订单仍为 2、接收次数仍为 14、接收字节不变；5249 个派生/索引/工作流文件 SHA 不变 |

第一单 `f66a5c1e-0eb9-4e82-8aac-9f55ad604cc3` 在首轮本地等待 600 秒后仍为 running，保持同一请求恢复后成功。第二单 `99ee618d-b6fc-4daf-9575-56194fb29a2c` 在本地等待 1200 秒后恢复同一请求，供应商于 13:35:33 UTC 返回 success，原件于 13:40:59 UTC 全部提交。两次等待超时都没有导致重复下单；没有主动破坏在途文件来模拟网络中断。

第一景在独立 `cube_stepwise` 中完成了 1 个切片 → 补齐 4 个切片 → 全部重跑复用。重跑快照保持 `789197993d1ce0c1588264f4e1f6d22472dc6402e25ce5901587ad35a8a8d040`。与主库对应四个切片的所有 12 类数组全量解码比较相等；源快照/计划不同，旁置元数据的哈希允许不同。

主库冻结来源为 `20260926T134059Z_0828bc8f`，来源 manifest SHA 为 `03c88856967e0fd44ae4c48f1335be89544c6917405401f1bc34cac75d86a770`。派生计划为 `71e3e7c87b5f792700b777643d28b56a8ebf76922e6ae3bfcb3444c99394dd4e`，派生快照为 `416e1ddb0b8a25c1a72f0f2d39ddced7e816fad2428381001d219759cefb7b55`，manifest SHA 为 `64f6af1f0373c47ee2af585bb029770f3f50a564686ee802d42322653a3c976a`。

`scene-audit` 新增三行局部质量结果，并将原件 CURRENT 推进到 `20260926T134632Z_2a43fb9a`；旧冻结快照未变，基准测试明确使用旧冻结版本，未混用移动的 CURRENT。

## 局部质量与格网适配

| Scene | AOI 请求像元 | 有效像元 | 有效覆盖 | 已分类像元中的 clear |
| --- | ---: | ---: | ---: | ---: |
| `private-scene-1` | 443556 | 443556 | 100% | 100% |
| `private-scene-2` | 443556 | 443170 | 99.912976% | 100% |
| `private-scene-3` | 443556 | 443556 | 100% | 100% |

这是原生像元中心口径的 UDM 统计，云/阴影为 0；clear 的分母是已分类像元，不能掩盖第二景的 386 个缺测像元。目录 footprint 多边形、整景 cloud 与本地 TIFF 有效掩膜是不同指标，因此第二景的目录覆盖 95.90% 与像元有效覆盖 99.91% 分开记录。

三景 TIFF 均为 EPSG:32735、3 m、8 波段 uint16，UDM 为相同 CRS/affine/尺寸的 8 波段 uint8；三景原点横纵坐标均为 3 的整数倍。本次实际源格网与固定目标格网**整数对齐**，主要验证重分块路径，没有因目标相位改变而混合像元。该事实不证明三景实际地物定位相同，也不覆盖任意错相位或跨投影重采样的真实精度。

## 查询实测与存储量

同一固定 tile、三次观测、波段 6/4/2、`clear-only`、raw DN，每条路径首次 1 次＋重复 3 次，共 24 次公开 API 调用。每次完整比对全部返回 DN/mask 哈希、观测 ID 与 UTC，全部相等。以下为重复三次的中位数：

| 查询窗口 | TIFF 时序 API | Zarr 时序 API | 返回 DN＋mask |
| --- | ---: | ---: | ---: |
| 1×1 像元窗口 | 114.50 ms | 122.12 ms | 27 B |
| 64×64 | 120.49 ms | 122.49 ms | 110592 B |
| 2048×2048 完整 tile | 3301.21 ms | 1129.71 ms | 113246208 B |

本机完整 tile 查询约快 2.92 倍，单像元/小窗口没有显示加速优势。1×1 行测试的是窗口 API，不是批量 `read_points`。512² chunk 和校验/索引开销不适合据此承诺“单像元一定更快”；后续仅在具体点查询任务有瓶颈时比较批量点读取、reader 复用和布局。这里未清除操作系统缓存；TIFF API 每次核验来源索引，cube reader 固定快照，两者共同构成应用 API 基线，不是纯格式速度比较。输出预算为每 reader 256 MiB，不是进程峰值内存上限。

| 数据 | 实际文件长度之和 |
| --- | ---: |
| 原件对象（含两个 manifest） | 2757487206 B |
| 其中三份 SR8 影像 TIFF | 2745542672 B |
| 其中三份质量 TIFF | 11900370 B |
| 主库 12 个 Zarr（含旁置元数据） | 331875957 B（316.50 MiB） |
| 主库当前 Parquet | 9778 B |
| 原件审计后当前七表 Parquet | 49088 B |
| 分步测试另存四个 Zarr | 133035914 B |

完整 Scene 与围绕 AOI 选取的四个 tile 覆盖不同，不能用这两个总量计算格式压缩率。tile 保留完整核心范围，地块分析仍需应用 AOI 掩膜。

## 回执和重现

本地 `qa` 保存 `scene_verify.json`、`scene_audit.json`、`cube_verify.json`、`cube_full_grid_check.json`、`cube_storage_identity.json`、`query_benchmark.json`、`replay_invariants.json`，以及下载/分步执行回执。摘要 JSON 记录这些文件的 SHA；快视图为 `qa/scene_20200917_preview.png`。token 和临时下载签名没有写入此回执。

验证工具遵循 Ponytail，复用现有依赖，无新增运行时框架。主要工具为 [全格网/抽样参考检查](../../tooling/check_real_scene_cube.py) 与 [查询基准](../../tooling/benchmark_real_scene_queries.py)。前者默认只抽样，必须指定 `--full-grid` 才遍历全部选中 store；默认最多 16 个 store，诊断索引扫描上限 10000 条，本次 12 条全部覆盖。Xarray 为可选检查，本次使用临时测试依赖路径，未加入生产依赖。

```powershell
$base = 'local-data/drc_east_2020_20260926'
& .\.venv\Scripts\python.exe tooling\check_real_scene_cube.py `
  --source-root "$base\raw" --cube-root "$base\cube" `
  --full-grid --report "$base\qa\cube_full_grid_recheck.json"
& .\.venv\Scripts\python.exe tooling\benchmark_real_scene_queries.py `
  --source-root "$base\raw" --cube-root "$base\cube" `
  --source-plan-id 9114df7d43901dc811b2 --plot-id DRC_EAST_VEGETATION_2020 `
  --source-snapshot 20260926T134059Z_0828bc8f `
  --cube-snapshot 416e1ddb0b8a25c1a72f0f2d39ddced7e816fad2428381001d219759cefb7b55 `
  --repeat 3 --report "$base\qa\query_benchmark_recheck.json"
```

本次未验证 SR4/Visual、真实 Scene→Basemap Quad 重投影、任意相位、跨 UTM 区、独立跨期配准、分类精度及误差校正面积。面积检查是计算一致性；UDM 是供应商质量标签；两者都不是独立地面真值。Xarray 回读有旁置 `metadata.json` 的非数组组件提示，结果检查通过，但不能等同完整 CF/GeoZarr 符合性。已完成的实际测试支持开始受这些边界约束的分析，不支持把所有产品或下游科学问题一概标为通过。
