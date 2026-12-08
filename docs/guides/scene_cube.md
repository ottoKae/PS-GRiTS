# 逐景影像格网化与读取

Scene cube 从本地已下载 PSScene 原件生成统一格网 Zarr，不新增 Planet 下载订单，也不替代原始 TIFF。

## 建立派生库

将 `PLAN_ID` 替换为原件计划 ID，并按研究区选择 UTM EPSG；下面的 32650 仅为投影示例。

```sh
psgrits scene-cube-plan --source-root local-data/scenes --source-plan-id PLAN_ID --output local-data/scene-grid --utm-epsg 32650 --resolution 3 --tile-size 2048 --chunk-size 512 --budget-gib 16 --min-free-gib 10
```

把返回的计划路径填入 `CUBE_PLAN.json`，然后生成和检查：

```sh
psgrits scene-cube-build --plan CUBE_PLAN.json --source-root local-data/scenes --output local-data/scene-grid --max-slices 2 --execute
psgrits scene-cube-status --output local-data/scene-grid
psgrits scene-cube-verify --output local-data/scene-grid --report local-data/scene-grid/verify.json
```

`--max-slices N` 是计划前 N 个切片，含已完成项；增大 N 继续处理。`--grid` 可指定完整格网，`--basemap-root` 与 `--basemap-representation-id` 可沿用已验证 Basemap 格网。各参数见 `psgrits scene-cube-plan --help`。

## 读取与使用

每份观测与 tile 形成独立 Zarr，索引记录时间、格网和来源。点位时序入口为 `psgrits scene-cube-point --help`；Python 入口见 [`scene_cube_reader.py`](../../src/psgrits/scene_cube_reader.py)，支持 `CubeReader.read_window`、`read_points` 和 `read_neighborhood`。

数据保留原始数值、有效性与质量掩膜，同日多景分别保存。共同格网解决像元位置与读取组织问题；需要精确跨期比较时，仍应检查稳定地物的配准效果。
