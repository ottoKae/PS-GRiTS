---
name: ps-grits-stand-downloads
description: Inspect, plan, download and resume Planet Basemap or PSScene imagery with PS-GRiTS; verify local archives and explain coverage.
---

# PS-GRiTS 下载

定位包含 `src/psgrits` 的仓库，先读取 README、AGENTS.md 和本次命令的 `--help`。以当前代码和用户指定的区域、日期及产品为准。

## 入口

- [入门与认证](../../../README.md)
- [Basemap 下载和读取](../../../docs/guides/basemaps.md)
- [PSScene 原件](../../../docs/guides/scenes.md)
- [格网派生库](../../../docs/guides/scene_cube.md)
- [ROI 与可视化](../ps-grits-roi-visual-delivery/SKILL.md)

## 工作流程

1. 查找已有合格数据，确认 AOI、时间窗、产品和输出目录。
2. 从当前进程读取 `PL_API_KEY`；Windows 终端未继承时读取当前用户环境变量。不要输出密钥。
3. Basemap 使用 `basemap-catalog → basemap-plan → basemap-fetch → basemap-verify`；PSScene 使用 `catalog → scene-plan → scene-fetch → scene-verify`。
4. 固定候选、预算与计划；在用户授权范围内执行并接续，不重复索取已有授权。
5. 保留原计划与输出目录恢复任务。Basemap 的 `--max-items` 是前 N 项；PSScene 是每批最多 N 景。
6. 检查实际归档与质量信息后报告新增、复用、失败、待处理数量及路径。进度查询不启动新下载。

仅需 RGB＋NIR 时选合适的 SR4；SR8 是完整景管线默认值，不代表所有历史日期都有八波段。旧 `quad-*` 月度归档沿用其独立格式。

区域覆盖、云量和下载完成状态分别检查。没有 UDM2 时不把质量未知记为无云；不把退出码 0 单独当成全任务完成。

技能和公开文档不写入账号、订单、签名 URL、个人目录或私人研究输入。运行记录保留在本地任务目录。
