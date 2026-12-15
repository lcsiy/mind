# Mind 项目研发约定

- 以仓库根的 README 和 pyproject.toml 为准。Python 3.14+，仅运行时标准库。启动入口为 `bin/mind`，开发验证优先使用 `bin/mind --help` 和隔离样例。
- `src/mind/domain` 放纯规则与端口，`application` 放用例编排，两层禁止导入基础设施。宿主实现位于 `infrastructure/adapters`，由 `bootstrap.py` 装配。不得给宿主运行时增加模型回退。
- 入口、状态流转与持久化变更先设 `OPENSPEC_TELEMETRY=0`，检查进行中变更，维护提案、设计、场景、任务和 README。验收后同步主规范并归档。
- 本仓库可能直接供定时任务读取。测试使用临时 MIND_HOME、隔离的 TOML、模拟运行时和合成输入。不要用实际配置启动 tick、send 或清理。不能把真实对话、个人模板、运行数据库、日志和凭据放入版本库或托管审查。
- 开发环境使用 `python3 -m pip install --group dev` 和 OpenSpec CLI。运行 `bin/check.sh` 做离线静态检查、类型检查、测试与规格验证。新 Python 文件用 `ruff format` 排版。独立测试命令为 `PYTHONPATH=src python3 -B -W error -m unittest discover -s tests`。
- 构建使用 `python3 -m pip wheel --no-deps --no-build-isolation --wheel-dir dist .`。核对差异、新增和忽略文件。离线提交钩子只检查暂存内容。仅按明确授权暂存、提交和推送。
