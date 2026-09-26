# PS-GRiTS 全仓库 Ponytail 审查

后续状态：本页保留原始审查结论与触发条件；R01–R13 已在 2026-09-27 修复并完成回归，当前状态见 [修复与发布准备回执](publication_ready_20260927.md)。

日期：2026-09-26。结论：**现有结构可以继续使用，无需重写；确认 4 项 P1、7 项 P2 和 2 项 P3。** 106 项现有测试全部通过，但定向故障复现证明订单、接收预算和索引完整性仍有测试空白。本轮是检查，未修改运行时代码，未提交订单、下载影像或修改真实归档。

检查基线为提交 `80e95d432bc6e106c83f73914fa8cd5f72e1c6b7` 加当前未提交改动；不能把结论当作对该提交单独的审查。生产文件 SHA 与复现回执摘要见 [机器记录](ponytail_repository_review_20260926.json)。本轮采用用户指定的 [Ponytail](https://github.com/dietrichgebert/ponytail)，读取本机 `Ponytail SKILL.md (local installation)`，按复用现有实现、最小根因修复和必要验证执行。

## 范围和已完成检查

| 范围 | 方法与结果 |
| --- | --- |
| 28 个生产 Python 模块，8122 行 | 分工审查公共客户端/CLI/资源预算、旧 Quad/B0/COG、新 Basemap、Scenes 原件/订单/快照、格网/质量/面积/预览；沿调用链核对 |
| 现有测试 | `python -m unittest discover -s tests -v`：**106 项通过，80.621 秒**；临时加入现有 `.tmp/cube_interop_deps`，包含可选 Xarray 验证 |
| 离线集成检查 | `python tooling/check_pipeline.py`：通过 RGBA/mask、修订、恢复、COG、校验和、取消任务等检查 |
| 环境与静态检查 | `pip check` 通过；67 个 Git 可见 Python 文件 AST 解析通过；`git diff --check` 通过，仅有既有 LF/CRLF 提示 |
| 文件与文档 | 扫描初始 135 个 Git 可见文件；发现 3 个本地文档断链，归为一项 P3 |
| 凭据轻量检查 | 未匹配私钥头或长字面量签名/API key 查询串；未读取用户 token，未审计全部 Git 历史，不等于完整安全认证 |
| 定向复现 | 使用合成小 GeoTIFF、本地 SQLite/Parquet/Zarr 和离线 transport，以下运行时问题均有可重复输出 |
| 已有 DRC 数据 | 只读核对三景都是 `sr8`、影像资产类型都是 `ortho_analytic_8b_sr`，订单仍为 2；未发现本轮错误产品复现条件出现在该归档中 |

P1 表示应在进一步批量下单前修复的订单或硬预算边界问题；P2 表示影响产品身份、科学读取或完整性结论；P3 为审计/维护问题。错误地块归属一项涉及主动修改并重算本地计划哈希，按其触发条件列 P2，不作为远程权限绕过。

## P1：优先修复

### R01：公共客户端会自动重复创建订单

- 位置：[core.py](../../src/psgrits/core.py) `168–206`，调用方包括普通 Scenes、双输出 Scenes、旧 Orders 路径。
- 触发：服务端已接受创建订单的 POST，但客户端收到 `URLError`；或者收到无法证明未创建资源的 5xx。
- 实测：离线 opener 模拟“已创建后连接失败”，一次 `client.json('POST', ...)` 创建了两个模拟订单，只把第二个 ID 交给上层。上层的未知提交保护没有机会拦截内部重试。
- 影响：可能重复提交已生效订单。本次是故障模拟，不表示此前真实订单已重复。
- 最小修复：在共享 HTTP 层区分可安全重试的请求；创建订单结果不明时立即交给现有 `post_unknown`/对账流程。不要在各调用方各写一套重试器。补“先接受再失联，POST 仅一次”的检查。

不能仅凭固定订单名称推断 POST 幂等。此建议符合 [HTTP 非幂等请求重试规则](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2)；Planet 的 [Orders 合同](https://docs.planet.com/develop/apis/orders/)将 `name` 描述为订单名称，本实现没有使用服务端幂等令牌。

### R02：普通 TIFF 下载未在下单前核对冻结计划

- 位置：[scene_orders.py](../../src/psgrits/scene_orders.py) `115–149`；普通 CLI 调用在 [cli.py](../../src/psgrits/cli.py) `538` 附近。
- 触发：注册计划选了 `scene-1/scene-2`，传入 JSON 将 `selected_scene_ids` 改为 `outside-frozen-plan`，保留原 `plan_id`。
- 实测：已经 POST 未冻结 Scene，随后才因交付角色不全报错。
- 最小修复：把 [scene_fetch_cube.py](../../src/psgrits/scene_fetch_cube.py) `67–70` 已有的“注册计划相等＋内容哈希”校验放到共享 `fetch_plan()` 入口。选景、profile、预算变化都必须在请求前拒绝；无需新增验证框架。

### R03：普通 TIFF 流程部分提交后重跑会新建订单

- 位置：[scene_orders.py](../../src/psgrits/scene_orders.py) `129–149`、`248–250`。
- 触发：两景文件已接收，第一条 observation 提交后、第二条提交前失败；用完全相同参数重跑。
- 实测：POST 集合从首次 `[scene-1, scene-2]` 变为新增 `[scene-2]`。因 pending 改变，请求哈希改变，未继续原订单。
- 最小修复：先恢复该计划未完成 submission 的冻结 request/item IDs，再决定新批次；复用 requests/submissions 账本或现有批次 checkpoint。不能仅依赖调用者保持 `max-items` 不变。现有 cube 分支已有部分提交测试，普通 TIFF 分支也需同样的故障检查。

### R04：写盘失败会漏计已经接收的字节

- 位置：[scene_archive.py](../../src/psgrits/scene_archive.py) `409–418`、`453–454`。
- 触发：`stream.read()` 成功后，`output.write()` 抛出磁盘错误；当前顺序是 read → write → budget.record。
- 实测：流已接收 4 B，持久预算计 0 B；失败结算释放了全部 4 B 预留。
- 影响：多次重试可能使累计实际接收量超过用户冻结上限，读前磁盘余量检查无法消除读后写入失败。
- 最小修复：复用 [basemap_download.py](../../src/psgrits/basemap_download.py) `46–48` 的先记接收量、后写盘顺序；预算记账自身失败时应保守保留预留。补读成功/写失败检查，不必重新设计预算账本。

## P2：身份、读取和完整性

### R05：仅按波段数把非 SR 资产接受为 SR8

- 位置：[scene_archive.py](../../src/psgrits/scene_archive.py) `482–488`、`541–553`；[scene_index.py](../../src/psgrits/scene_index.py) `289–304`。
- 触发：SR8 订单的交付 manifest 将影像标为 `ortho_analytic_8b`，而非 `ortho_analytic_8b_sr`；TIFF 仍有 8 波段。
- 实测：接收、observation、快照发布均成功，`scene-verify` 返回 `accepted=True`。
- 最小修复：在共享资产/observation 接收处按 `profile_config()` 检查角色对应的官方 asset type；快照关系检查也拒绝旧错配记录。`scene_cube_plan` 已有这项检查，应前移复用，不能只在建库时补救。该故障未出现在已经下载的 DRC 三景中。

### R06：Basemap 账本丢失会被当作空归档验证成功

- 位置：[basemap_archive.py](../../src/psgrits/basemap_archive.py) `301–304`、`351–361`；[cli.py](../../src/psgrits/cli.py) `243–249`。
- 实测：合成归档的 cubes 和非空 Parquet 尚在，移走 `basemap.sqlite` 后，`basemap-verify` 仍退出 0，报告 `verified=0, corrupt=0`。
- 最小修复：区分尚未创建的空目录与已发布归档缺账本；完整验证对比当前索引与账本的成员集合，不能只枚举剩余数据库行。补“缺库/缺行而索引仍非空”的检查。

### R07：Basemap 历史索引的查询列与来源记录可不一致

- 位置：[basemap_archive.py](../../src/psgrits/basemap_archive.py) `395–401`；完整验证 `351–361`。
- 实测：仅把 Parquet 扁平 `product_id` 改掉，保留 `record_json`，显式历史 snapshot reader 仍返回成功；直接 PyArrow 筛选看到的产品却不同。当前指针 SHA 已不匹配时，archive verifier 仍报告一个观测 verified、退出 0。
- 最小修复：复用 `publish_index()` 的行投影规则，从 record 重建预期表，核对全部查询列/schema；历史 reader 与 verifier 共用此检查，后者另核 current pointer/SHA/generation。
- 边界：默认 reader 会检查 current 文件 SHA；问题不是默认 reader 普遍不校验，而是历史路径及完整验证的覆盖不同。

### R08：同格网、不同 Basemap 参照不能联合读取

- 位置：[scene_cube_reader.py](../../src/psgrits/scene_cube_reader.py) `178`；身份规则在 [scene_cube_plan.py](../../src/psgrits/scene_cube_plan.py) `222`。
- 实测：两个已核验 Basemap representation 的 CRS、affine、尺寸完全相同，分别作为两景的参照。得到 1 个 product ID、1 个 grid ID，query 返回两景；read_window 却报 incompatible grids。
- 原因：身份计算排除了 `basemap_reference`，reader 比较完整 grid 字典时又把引用差异当作空间差异。
- 最小修复：比较真正的格网身份/像元结构，保留 dtype/chunk 检查；各观测的 Basemap 来源信息继续保存。补同格网不同参照的联合窗口测试。

### R09：派生计划可发布不属于冻结来源的地块关系

- 位置：[scene_cube_plan.py](../../src/psgrits/scene_cube_plan.py) `397`；[scene_cube.py](../../src/psgrits/scene_cube.py) `322–340`、`424–429`。
- 触发条件：修改生成计划的 membership.plot_id 为来源计划不存在的名称，**重新计算 plan_id**。普通未重算哈希的损坏会被现有校验拦截。
- 实测：validate 和 ingest 均接受；发布后按该虚构地块可以查询到两景。
- 最小修复：执行前把 source_plan_id、每条选中 membership 及其 slice 对应的 scene/profile/processing 重新绑定到冻结源快照；复用规划阶段已有的 membership 比较规则。补重新计算哈希后的错误地块、错误来源计划和错误 slice 关联检查。

### R10：旧 Quad 云质量统计忽略合法零值

- 位置：[quad_quality.py](../../src/psgrits/quad_quality.py) `111–120`。
- 实测：16 个有效像元，8 个 clear、8 个 cloud，UDM nodata=0。旧路径只用 UDM 第一波段 mask 判定 known，输出 `known=8, clear=8, cloud=0`，而不是 known=16、cloud=8。
- 最小修复：按各分类波段联合语义及版本判断已知质量，复用 Scenes 已有的合法零值处理规则；不能以 clear 波段的零值判定所有类别缺测。补 clear/cloud 各半样本。
- 范围：旧 `quad-audit` 路径；不表示已修复的 Scenes QA 或尚未接入附件的新 Basemap 路径有同样输出。

### R11：旧 Quad 验证可在零窗口检查下报告 verified

- 位置：[cube.py](../../src/psgrits/cube.py) `327–344`。
- 实测：将合成归档的 provenance.window_hashes 置空，`verify_active_components()` 报 `status=verified, windows_checked=0`。
- 最小修复：验证非空、完整、无重复的数组/窗口覆盖，再比对像元哈希；已有新 Basemap/Scenes verifier 提供相应覆盖检查范例。不要把旧格式和新格式整体合并重写。

## P3：维护问题

### R12：预算耗尽的 blocked 审计行被回滚

[resource_guard.py](../../src/psgrits/resource_guard.py) `126–132` 的 `reserve_up_to()` 在同一事务内插入 blocked 后抛异常，`_session()` 回滚。1 B 预算耗尽再申请时，实测只剩此前 committed 行；预算没有超限，缺的是拒绝记录。沿用同文件 `reserve()` 的提交后抛错处理即可，补审计行持久化断言。

### R13：三个旧文档链接失效

[b0_production_plan.md](../b0_production_plan.md) `496` 的两个 skill 相对路径不存在；[cog_download.md](../cog_download.md) `242` 的 v8 设计链接不存在。应使用实际仓库内文件或稳定上游地址；历史设计若未随仓库提供，应明确标注，不制造本地路径。本轮未替用户改写历史设计内容。

## Ponytail 判断与最小处理顺序

保留 TIFF 原件、独立 Zarr、SQLite 操作账本和 Parquet 查询快照：它们分别承担来源、像元、事务恢复和检索职责，不能为了减少文件类型删掉来源或恢复保证。固定区域 UTM 与精确 Quad 分开也有明确用途，不宜为统一接口强行混库。

不建议增加服务层、通用存储后端、分布式调度、缓存框架或自动精配准。此次缺陷集中于**已有规则没有放在共同入口、不同路径使用了不一致的规则、验证只覆盖了部分证据**。最小修复顺序为：

1. 公共 POST 重试、共享冻结计划、普通批次恢复、接收记账顺序（R01–R04）。
2. 共享 profile/资产类型和来源 membership 校验（R05、R09）。
3. Basemap 索引/账本完整验证与 Quad 参照读取兼容（R06–R08）。
4. 旧 Quad QA/验证、预算审计行和文档链接（R10–R13）。

每个根因只补一个能失败的对应检查，复用现有 fixtures；完成相关修复后再跑受影响测试和全套回归。106 项通过不覆盖上述注入条件，也没有必要为了修复这些离线缺陷重新下载影像。已声明的 SR4/Visual 实测、真实跨期配准、统计误差校正面积、全球路由及全规模性能合同仍属能力边界，未虚列成代码缺陷。

## 本机复现与证据

所有命令在仓库根运行；脚本创建自己的合成目录，不读取或修改真实影像，也不发送 Planet 请求。脚本当前断言用于证明缺陷仍存在，修复后应改为正式回归测试的拒绝/恢复断言。

```powershell
.\.venv\Scripts\python.exe .tmp\ponytail_review_20260926\repro_shared_and_legacy.py
.\.venv\Scripts\python.exe .tmp\ponytail_review_20260926\scenes_repro.py
.\.venv\Scripts\python.exe .tmp\ponytail_review_20260926\basemap_audit_repro.py
.\.venv\Scripts\python.exe .tmp\ponytail_review_20260926\scene_f7cbde5553\reproduce.py
```

`.tmp` 是本机复现工作区，不随 Git 分享；本记录及相邻 JSON 保留触发条件、实际输出摘要、源文件和复现脚本 SHA。文件/像元本次无损与这些异常分支存在缺陷可以同时成立；此前真实数据验收仍只适用于其已执行的范围。
