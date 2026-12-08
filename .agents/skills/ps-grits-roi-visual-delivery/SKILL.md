---
name: ps-grits-roi-visual-delivery
description: Prepare user-selected PlanetScope ROIs, aligned RGB/NIR quicklooks, comparison slides and large or chat-sized GIFs from existing imagery.
---

# PlanetScope 选区与可视化

复用已有影像与用户认可的显示方案，按同一 ROI、日期清单和显示参数制作快视图。下载步骤配合[下载技能](../ps-grits-stand-downloads/SKILL.md)，操作依据见[可视化指南](../../../docs/guides/visualization.md)。

1. 先检查本地来源、选区和已完成成果。只更新展示时不重新下载。
2. 用快视图确定 ROI，保存 WGS84 边界并回显；检索 ROI 内覆盖与云量后选景。
3. 经授权提交下载。完整景与 Orders 裁剪是不同入口，不臆造 `scene-fetch --clip`。项目 GUI 由案例脚本组织，当前没有通用启动命令。
4. 保留原 TIFF。派生影像使用统一 CRS、范围、分辨率和像元原点；在稳定地物上检查残余偏移。
5. 读取正确波段和反射率缩放。真彩色为 R/G/B，假彩色为 NIR/R/G。固定全序列显示参数，雪景压缩高光，暗草地可统一提升中间亮度；不默认锐化或逐景直方图匹配。
6. 从同一组 PNG 生成左假彩色、右真彩色 PPT，以及大 GIF、小 GIF。按用户指定顺序循环并显示真实日期。
7. 检查全部帧、尺寸、日期与文件链接，交付可离线使用的文件夹。

科学数据与显示派生图分开保存。官方比例因子、官方显示示例和项目自定义曲线分别记录；不把局部去色等显示修改回写为反射率。不得跨日期补云后声称是单景观测。

公开分享的资源只包含授权展示的图片和必要来源说明，个人路径、账号、订单及签名链接留在本地。小 GIF 的体积控制不保证所有微信客户端直接播放，应以实际客户端为准。
