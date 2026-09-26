# GitHub 发布范围

本仓库以 Apache-2.0 发布代码。公开输入使用 [合成配置](../config/example/README.md)；真实下载文件和研究输入不属于公开示例。

## 纳入与排除

- 纳入：生产代码、合成回归测试、工具、许可证、配置模板、设计文档和脱敏执行摘要。
- 排除：API key、环境文件、TIFF、Zarr、SQLite、真实 AOI/标签/候选、冻结来源清单、运行目录和发布包本身。
- 历史真实配置及清单仍在原本机路径，Git 索引中移除，不删除本地原件。文档脱敏前副本保存在被忽略的 `.tmp/publication_20260926/originals/`。
- 文档中的 `local-data/` 是可替换的示例根；`private-scene-*` 和 `<private-order-id>` 是脱敏别名，不能用于 API 请求。历史执行指标保留，哈希仍指对应的原始运行证据。

## 待提交检查

在仓库根运行：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tooling\check_pipeline.py
.\.venv\Scripts\python.exe tooling\check_publication.py
git diff --cached --check
git diff --cached --stat
```

`check_publication.py` 检查 **Git 索引中的实际内容**、本地文档链接、公开输入范围、常见凭据模式和机器路径；新文件必须先 `git add`。它不读取用户 token，也不联网。模式扫描不能替代完整安全审计。

## 更新已有 GitHub 仓库

当前更新提交到 `https://github.com/ottoKae/PS-GRiTS` 的 `main` 分支。完成检查后，以清晰的提交说明记录功能、修复及验证，再正常推送到 `origin main`。发布对象是源代码及文档，ZIP 只作为可选本地快照，不代替仓库更新。

已有 Git 历史曾跟踪真实研究输入。本次仅从最新代码树移除这些文件，保留本地原件及原提交历史；历史版本仍可查看，不将当前树的清理称为历史清理。

代码不含账号权限或 Planet 数据授权；周/双周、SR4/Visual 等尚未真实验收的范围继续按 README 明示。离线回归不替代新的真实产品验收。
