# P5a 历史预算偏差处置决定

| 字段 | 当前值 |
| --- | --- |
| 决定 ID | `P5A-HISTORICAL-BUDGET-20260920-01` |
| 状态 | `accepted`：历史限制已披露并接受 |
| 决定人 | 项目负责人（本会话用户） |
| 生效时间 | `2026-09-20T21:56:38.8872998+08:00` |
| 授权依据 | 用户明确要求执行 `docs/b0_production_plan.md`；本决定仅完成该计划的历史偏差结案步骤 |
| 原报告状态 | `promotion_eligible=false`，阻断为 `historical_online_budget_unknown` |
| P5b 执行批准 | 未批准；须关联另一份已冻结、明确获批的批次清单 |

本决定依据用户随后“执行 `docs/b0_production_plan.md`”的明确指令生效。[生产计划第 10.6 节](../b0_production_plan.md#106-下一步历史偏差结案与独立-p5b-批次)规定其边界。该指令允许结案历史限制和准备可审查的 P5b 批次，不代表对尚未形成时未知的 P5b 清单与预算作出执行批准。

## 事实与决定

既有阶段报告为 `expected=64, passed=64, blocked=failed=pending=0`；本地补验收报告为 `local_contracts_passed=true`。原在线运行没有持久累计接收账本。`734,959,023 B` 是已知成功来源字节及历史累计接收量下界，不能证明原运行符合 4 GiB 预算，也不能证明已经超支。再次下载只能形成一次新的运行，不能恢复第一次运行的流量证据。

**项目负责人接受原 P5a 历史累计接收量无法追溯这一已披露限制，允许后续批次另行冻结并申请执行批准。** 本决定不改变原 P5a 报告，也不授权新增 Planet 接收。

决定生效后的边界：

1. 原清单、阶段报告、`promotion_eligible=false` 和历史未知事实永久保留；不倒填历史接收量，不手工修改旧报告，也不为结案重下载或重跑像元验证。
2. 例外只涉及原运行的历史资源记录。像元、来源身份、提交、修订、有效配置和未来资源护栏继续有效；不得据此豁免未来失败或扩大本次例外范围。
3. P5b 仍须独立冻结来源清单、累计起点、新增接收预算、输出根、阶段/账本身份和执行版本，明确获批后才能运行。本决定本身不授权任何新增来源接收。
4. 新账本零起点只表示新批准阶段尚未接收字节。项目历史总量仍未知，不从旧 4 GiB 推算可用余额，也不把单独批准 P5b 写成追认旧预算合规。

接受历史处置与批准 P5b 是两项独立决定。本文件只记录前者；P5b 执行仍保持 `pending`，须引用已冻结批次的摘要、预算和输出根另行明确批准。

## 关联证据

证据根：`D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\archive\qa\`。本次只读核对下列文件；未修改回执或重新执行测试。

| 原始文件 | 文件字节 SHA256 |
| --- | --- |
| `canary_stage_report.json` | `56ce7562275cebeced58f6649053ca0a9bb62870c512ca4b64f82d0cd44959e9` |
| `p5a_supplemental_report.json` | `3d3ce155431db8b5a7528cd4547571f239b01dad1d14047fda2161be74e3d7a0` |
| `resource_guard_report.json` | `d5ea30735c68a999c389231df6812e0926ee0455dae6f5f07bd46ee4b3239a4c` |

另关联同目录的 `canary_sources.csv`、`pixel_integrity.json` 及[执行摘要](../evidence/b0_production_execution_20260920.md)；上述摘要只作为叙述入口，原始回执为证据。

- 原清单：`D:\PlanetScope_plot_validation\PSB0_canary_64_20260920\plan\quad_plan.json`。既有执行摘要登记的 CRLF 字节 SHA256 为 `708ad0b3b7b47ad91040afa608d9f97c83d87259c0cf79030be51b482374e611`，LF 规范化摘要为 `dd274fedbed46694d647311bb4b550893831e3d863a284932b84d38eeb46e29a`；两种摘要口径不能混用。
- 冻结配置：`D:\PlanetScope_plot_validation\PSGRiTS_zarr_ab\b0_sharding_20260920_v3\freeze\frozen_config.json`。本次只读取得的文件字节 SHA256 为 `b82df6a629fd5fd081587baac3eb4c190c98ea2b29d7d7396886d337896c50de`；文件内配置标识为 `d174f6a277a0d6fb85593b69b465e53b77a0a2c1d96e7368a8e3c4ef42ec3172`，二者含义不同。
- 代码版本依据：本次仓库 HEAD 为 `be708122835b948d92cf3c6ff7f8e5c587cf3a37`，工作区存在未提交实现。该 HEAD 只是基线，不能单独代表原执行版本或当前 B0 实现。既有代码与验收入口关联见[执行摘要](../evidence/b0_production_execution_20260920.md)；P5b 冻结时必须另记录实际执行代码提交，或含未跟踪源码在内的源码快照摘要，不追造原运行版本。

## 结案与下一批的关系

该偏差现记为“已披露并接受的历史限制”，旧 P5a 自动晋级结果仍为 false。P5b 的独立批准须引用本决定 ID 和获批批次摘要；其运行结果在新阶段报告中记录，不覆盖本文件所引用的原始报告。这样结束无法补回的历史证据事项，同时继续约束所有未来接收。
