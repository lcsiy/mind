# Proposal

## Why

宿主可直接加载仓库根的技能文件，额外的同名子目录增加了路径维护成本。

## What Changes

将通用技能上移至仓库根，保留技能名和内容。调整直接加载配置、工作区引用、测试和说明。移除不再使用的副本安装命令与其专用测试。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `mind-control`：约定唯一源为根目录 SKILL.md。

## Impact

更换入口路径并移除副本安装方式，不触碰人设、心智策略和调度。
