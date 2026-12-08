# Basemap：下载、存储和读取

Basemap 是 Planet 提供的合成影像。选择系列决定 Visual／地表反射率产品及合成周期，查询日期决定取哪些成品。下载命令见 [README](../../README.md#下载-basemap-合成影像)。

## 数据组织

新版流程为 `basemap-catalog → basemap-plan → basemap-fetch → basemap-verify`。它下载与 AOI 相交的完整 Quad 主影像，保留实际格网、波段、数据类型、有效掩膜和来源属性。

```text
local-data/basemaps/
  cubes/              每份来源观测的 Zarr
  plans/              下载计划
  index/              Parquet 索引快照
  basemap.sqlite      观测记录
```

每个 Zarr 保存一份观测，影像值在 `image/band_1` 等数组，有效掩膜在 `image/mask_1` 等数组；形状为 `(1, y, x)`。临时 TIFF 入库后清理，归档保留解码像元，而非原 TIFF 文件字节。独立附件的下载能力请以当前 CLI 为准。

## 读取一个窗口

```python
from pathlib import Path
import zarr
from psgrits.basemap_archive import records

root = Path("local-data/basemaps")
rows = records(root)
row = rows[0]  # 从记录中选择所需产品、日期和 Quad
group = zarr.open_group(str(root / row["store_path"]), mode="r")
pixels = group["image/band_1"][0, 100:200, 100:200]
valid = group["image/mask_1"][0, 100:200, 100:200] > 0
```

跨日期读取接口为 `psgrits.basemap_archive.read_timeseries(root, product_id=..., quad_id=..., bands=...)`。波段编号从 1 开始；该接口会读取所选观测的完整波段，大范围任务优先采用上面的分窗口访问。

## 继续下载与来源修订

`basemap-fetch --max-items N` 处理原计划前 N 项，包含已完成项；增大 N 可继续向后处理。同一计划与输出根可复用已有数据。供应商修订需要重新计划时使用 `basemap-plan --refresh`，新旧版本分别保存。

早期 `quad-*` 命令服务于旧版月度 Visual 归档，结构与新版不同。已有旧库沿用其读取入口，新任务使用 `basemap-*` 和独立输出目录。
