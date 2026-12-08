# PSScene：逐景产品与原始文件

PSScene 保留单次拍摄时间，适合观察变化过程。下载流程和示例见 [README](../../README.md#下载-planetscope-逐景影像)。

| Profile | 产品 | 主要文件 |
| --- | --- | --- |
| `sr4` | 四波段地表反射率 | TIFF、UDM2、XML、item JSON |
| `sr8`（默认） | 八波段地表反射率 | TIFF、UDM2、XML、item JSON |
| `visual` | RGB 可视化 | TIFF、item JSON |

`scene-plan`／`scene-fetch` 下载完整景。`catalog` 生成候选表，选择 `selected=true` 后建立计划；可用资产取决于具体景和账户。候选表中的 SR8 提示不代表历史 SR4 一定不可用。

## 下载与恢复

`scene-fetch --max-items N` 每批处理最多 N 景。继续执行同一计划会接续未完成订单，或选择下一批未完成景。用 `scene-status` 查看进度，`scene-verify` 检查归档文件。资源预算是本地接收量限制，与账户面积额度不同。

## 保存在哪里

原始文件位于 `objects/`，订单与计划位于 `orders/`、`plans/`，SQLite 和 `index/` 中的 Parquet 表记录影像、资产与区域之间的关联。`index/CURRENT.json` 指向当前已发布索引。

TIFF 可用 QGIS 或 Rasterio 打开：

```python
import rasterio
from rasterio.windows import Window

with rasterio.open("path/to/surface_reflectance.tif") as src:
    rgb = src.read([3, 2, 1], window=Window(100, 100, 256, 256))  # SR4
    print(src.crs, src.transform, rgb.shape)
```

SR8 的自然色组合为 6／4／2。反射率缩放依据产品元数据处理，预览显示与分析值分开保存。整景云量用于初筛；目标区域质量可结合 UDM2 和 `scene-audit` 检查。

统一格网和时序查询见 [格网指南](scene_cube.md)，GIF／PPT 展示见 [可视化指南](visualization.md)。
