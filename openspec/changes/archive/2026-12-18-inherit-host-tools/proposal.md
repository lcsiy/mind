## Why
模型与工具权限之间的特殊分支会导致切换主会话模型时权限语义随之变化。用户希望由 OpenClaw 统一决定可用工具，同时保留上下文和调用次数的优化。

## What Changes
所有 Mind 创建的 OpenClaw 一次性回合都省略工具覆盖参数，保留模型继承、会话路由、轻量引导和禁止自动投递。

## Capabilities
### Modified Capabilities
- `openclaw-adapter` 统一工具权限继承行为。

## Impact
仅调整 OpenClaw 适配器、测试和接入说明。宿主配置、领域漏斗和任务授权流程保持原样。
