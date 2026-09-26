# 新 Basemap 原生 Zarr＋Parquet：真实单 Quad 测试

完成时间：2026-09-26 04:15:28 UTC（北京时间 12:15）。状态：通过。本次使用用户配置的 API Key 真实访问 Planet；只做 Basemaps API 查询与直接主影像下载，未创建 Orders。

## 数据与冻结范围

| 项目 | 结果 |
| --- | --- |
| AOI | `config/w16_007360/download_aois.geojson`，W16_007360，约 4×4 km |
| Mosaic | `global_monthly_2026_01_mosaic` |
| Mosaic ID | `7589103d-3081-4ba6-b5da-f5ddace6a396` |
| Quad | `572-1019`，目录仅选中 1 项 |
| 原始 first/last_acquired | `2026-01-01T00:00:00.000Z` / `2026-02-01T00:00:00.000Z`；原值保留，不推断 nominal 端点 |
| 影像 | 4096×4096，RGBA，4×uint8，EPSG:3857 |
| 接收预算 | 总计 256 MiB；单资产 128 MiB；最低磁盘余量 10 GiB |
| 实际接收 | 19,820,665 bytes，18.902 MiB，一次成功尝试 |
| Zarr 文件大小合计 | 34,091,690 bytes，32.512 MiB，含像元、mask 与元数据；不是磁盘分配空间测量 |
| 源 SHA256 | `cd868f8fe408bcb0450df21b0f3f353caf80235e2f0988cead26de5bcfc855dd` |
| Plan ID | `698ee9793919887e6ec7d358017641e7f780ad16e2d0276ef9e8f7032d7f85b5` |
| Product ID | `9d18b65c8ac93e21d8bec57d928e6791d3a3aaed55cc3bd40452e68f605bb667` |
| Representation ID | `014dbeb2da279b49fd503d66196b34f7b9fd61eab780b879013381d7132396fc` |

独立输出根为仓库内 `.tmp/basemap_smoke_20260926/archive`，已被 Git 忽略，没有写入旧 B0/Scenes 库。凭据从 Windows 用户环境读入进程，未写入计划、报告或源代码；受限会话看不到宿主用户环境，真实认证/下载在获准的宿主执行环境完成。

## 检查结果

1. `basemap-catalog → basemap-plan → basemap-fetch` 预览和实际下载成功，首次结果 `committed`。
2. `basemap-verify` 返回 `verified=1, corrupt=0`，核验 4 个影像波段＋4 个 mask 的 512 个空间窗口。
3. `read_timeseries()` 成功读取已发布快照；每个影像/mask 数组形状为 `(1,4096,4096)`，dtype 均为 uint8。
4. SQLite 唯一记录与 Parquet `record_json` 完全一致；目录 dtype、CRS、Quad 大小均与真实栅格一致。
5. 从真实 transform/CRS 计算的 WGS84 范围与目录 bbox 一致（绝对容差 1e-7 度），完全包含本次 AOI。
6. RGB mask 与 Alpha 一致；Alpha 全为 255，共 16,777,216 个有效像元。预览可见云，因此有效覆盖不能当作无云覆盖。
7. 同一冻结计划重跑为 `reused`，`received_bytes=0`；来源版本、store 路径、Parquet generation、累计预算和下载尝试次数均不变。
8. 临时 `.part` 已清理。临时 TIFF 在入库后删除；写入阶段已比较源 TIFF 与 Zarr 解码像元，后续核验使用固定窗口指纹，不声称能恢复原 TIFF 压缩字节。

## 本地结果与复验

以下路径相对上述输出根：

```text
cubes/90d06fa2e3e54c2c/6ab18a00eac0d1c05678/dd03ed9f8a8e2c18/5b112195fb89/014dbeb2da279b49fd503d66196b34f7.zarr/
index/fdc359a29c7c8e82a887b1dc/observations.parquet
qa/verify.json
qa/smoke_result.json
qa/preview.png
```

预览为 1024×1024，每四个像元取样，不做拉伸；它是显示用副本，源 Zarr 不变。复验无需 API Key 或网络：

```powershell
.\.venv\Scripts\python.exe .tmp\basemap_smoke_20260926\verify_smoke.py
```

本次验证范围限于一个真实月度 Visual 主影像及其本地复用，不替代 SR4/SR8、SuperRes、非月度、多产品并行和来源修订的线上验收。独立 UDM2/confidence/sourcetrace 未请求，归档记录明确为 `ancillary_assets_status=not_requested`。
