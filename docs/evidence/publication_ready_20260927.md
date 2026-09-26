# Basemap 周期选择、审查修复与发布准备

完成日期：2026-09-27。基线为 `80e95d4` 加原有未提交功能；沿用 Ponytail 的共享入口、最小修复和现有 fixtures。本次没有提交 Planet 订单或影像下载，没有修改真实归档。本回执记录上传前验收；后续按用户要求提交到现有仓库的 `main`，提交与推送状态以 Git 历史及远端为准。

## 周期和输出

`basemap-catalog` 新增可重复 `--cadence`。常规选项为 `weekly`、`biweekly`、`monthly`、`quarterly`；多个选项取并集，默认不限。原始 provider interval 决定周期，筛选与时间窗口独立，过滤原因和选择规则可追溯。历史/扩展的 `semiannual`、`annual`、`custom`、`unknown` 保留。周/双周模拟目录、产品隔离和像元回读通过，月/季沿用既有真实验收；没有把半年/年度或周/双周写成已真实下载。

Scenes 继续支持 TIFF 原件、同一命令保留 TIFF＋Zarr、已有 TIFF 后续独立建库；没有自动删除 TIFF 的 Zarr-only 模式。

## 原审查 R01–R13

| 项目 | 修复与验证 |
| --- | --- |
| R01 | 公共客户端对未知 POST 结果不自动重试；GET 保留重试，模拟已接受后失联验证只发一次 POST |
| R02 | `SceneArchive.validate_plan` 被普通和双输出入口共用，选景/profile/预算或哈希不符在请求前拒绝 |
| R03 | 从未完成 submission 恢复原 request/item IDs；部分/全部 observation 提交后失败以及 max-items 改变均复用原单 |
| R04 | 读到的字节先计费后写盘；写盘失败和不完整响应计量不丢，记账失败保留未知消费预留 |
| R05 | 注册、observation 提交与快照核对 profile 对应 asset_type；额外核对角色→asset_id 和 processing，拒绝时不更新 active |
| R06 | 已创建 Basemap 归档缺账本明确失败；当前索引、历史成员和落盘 store 与账本核对 |
| R07 | 共用 Parquet 投影，历史/当前索引所有查询列和 schema 必须与记录一致，核验 CURRENT 的路径、generation、SHA |
| R08 | 联合读取比较实际格网结构，允许同格网的不同 Basemap 参照，各自溯源仍保留 |
| R09 | 执行前重新绑定冻结 source plan、源资产、选景和 AOI×source×tile 成员；重算计划哈希不能绕过 |
| R10 | 旧 Quad 复用 UDM 分类语义，合法零值保持已知；显式 mask、类别冲突和 blackfill 仍无效 |
| R11 | 旧 Quad 验证全部数组和唯一完整窗口覆盖；兼容同一年度 store 的不同月份使用不同写入窗口 |
| R12 | 预算耗尽拒绝记录提交后再抛错；重开账本仍保留 blocked 行 |
| R13 | 修复三个文档断链；历史未发布文档明确标注，不伪造本地链接 |

交叉复核发现并修正了 R11 的旧分块兼容问题，以及 R05 所在提交入口的角色绑定缺口；对应测试已进入正式测试集。原始发现仍保存在 [历史审查](ponytail_repository_review_20260926.md)，其中错误输出描述的是修复前状态。

## 最终验证

| 检查 | 结果 |
| --- | --- |
| 完整单元/回归 | **130 项全部通过，83.566 秒**，含既有临时依赖提供的 Xarray 互操作检查 |
| `tooling/check_pipeline.py` | 通过 RGBA/mask、回填、恢复、修订、完整性、COG 与取消任务检查 |
| Python 静态解析 | 71 个公开 Python 文件通过 |
| `pip check` | 无损坏依赖 |
| Wheel 构建与导入 | 构建成功；28 个生产模块、README、LICENSE 完整；从独立 wheel 解包目录导入并运行 CLI 帮助成功 |
| 发布范围 | 对 Git 索引及生成的 ZIP 检查：无排除的数据文件、机器路径、匹配到的常见凭据模式或本地文档断链 |
| 本地原件 | 真实配置、清单和影像仍保留；没有在文件系统删除研究输入 |

构建使用项目已经声明的 setuptools，仅在忽略的临时目录补齐构建工具；没有新增运行时依赖。日志位于 `.tmp/publication_20260926/`，源模块摘要、测试日志摘要见 [机器回执](publication_ready_20260927.json)。扫描为有限模式检查，不等于完整安全认证。

## 发布文件与历史

新增 Basemap/Scenes 模块、测试、文档已纳入 Git 索引。31 个既有真实输入/冻结运行文件从索引移除并加入忽略，原件仍在；另有原本未跟踪的 DRC 配置保持本地。5 个合成配置文件替换 README 的真实研究示例。23 份文档的机器路径/来源标识已脱敏，脱敏前副本保留在 `.tmp/publication_20260926/originals/`。

此次通过正常提交更新现有 GitHub 仓库的 `main`，保留原有历史。历史中的旧研究配置不因最新版本移除而消失。不含 `.git` 的源码 ZIP 仅作为此前验收的可选本地快照，包与 manifest 位于被忽略的 `release-artifacts/`，不随此次提交上传；流程见 [发布说明](../publication.md)。

代码保持开发版定位：未知订单提交仍需已有对账流程，预算记账异常采取保守占用；新的真实产品、跨期配准、分类/统计面积精度与全球大规模性能仍须各自验收。
