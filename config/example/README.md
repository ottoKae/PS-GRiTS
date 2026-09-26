# 合成配置示例

这些坐标、地块名称和窗口仅用于说明输入格式，不对应已有研究标签或下载订单，也不是已验证的 Planet 可下载样区。

- `download_aois.geojson`：WGS84 AOI，`plot_id` 为 `example-plot`。
- `research_polygon.geojson`：相同合成地块，供覆盖/质量示例使用。
- `time_windows.csv`：Basemap 时间窗口；产品周期由 `--cadence` 选择。
- `time_windows_scenes.csv`：PSScene 检索窗口。

将副本保存到被忽略的 `config/local/<任务>/`，替换为自己的 AOI、时间和预算后，再检索及预览。示例中心位于南半球 UTM 17 区，可用于理解 `--utm-epsg 32717`；真实任务必须按真实 AOI 选择投影。

历史真实研究输入与冻结来源清单保留在原本机路径，已从发布文件集合排除。
