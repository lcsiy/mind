## ADDED Requirements

### Requirement: 可选的 Mind 自主兴趣
系统 SHALL 在显式启用时复用思考回合的 public_interests，导出短期公开检索主题，MUST NOT 从对话、念头或默认词表直接构造搜索词。

#### Scenario: 有兴趣没有行动
- **WHEN** 收件箱只提供合规主题与空念头列表
- **THEN** 入库提交后只投影短主题及有效时间，不产生任务，不增加模型调用

#### Scenario: 重复和过期
- **WHEN** 重放同一收件箱或超过 72 小时
- **THEN** 重放不续期，过期词不能用于后续搜索

#### Scenario: 后台感知
- **WHEN** 配置使用插件共享发现
- **THEN** 只请求 sense 模式的短候选，线索不重复进入上下文，引用其 ID 的想法只记录观察

#### Scenario: 关闭集成
- **WHEN** 未启用共享兴趣
- **THEN** 不导出兴趣，保留显式关键词搜索适配能力
