# development

当前工作版本：**v0.2.0（雨课堂对接，文档定稿待实施）**（v0.1.1 已发布，tag `v0.1.1`）

## v0.2.0（雨课堂对接）

v0.2.0 文档只写相对 v0.1.1 的增量，未覆盖的部分沿用下方 v0.1.1 / v0.1.0 文档。

- [接口探查报告](v0.2.0/yuketang-api-recon.md) —— **五步链路登录态实测**（班级→考试→提交→附件→名单）+ 数据形态结论 + 下载策略/动线/Cookie 方案定案记录；P-031 产出
- [架构增量](v0.2.0/architecture.md) —— `app/integrations/yuketang/` 集成层 / 扫码中转与凭证加密 / 数据模型（yuketang_sessions + batches.source）/ **导入管线复用 parse 路径（六页与引擎零改动）** / 对雨课堂只读与克制策略
- [任务拆解](v0.2.0/task-breakdown.md) —— Step 1~6（扫码连接 / API 封装 / 前端三页 / 导入管线 / 真数据锚点 / 发布收口），每步标注 FR·AC
- [测试策略](v0.2.0/testing-strategy.md) —— 脱敏 fixtures 全 mock + 导入轨迹断言 + **实验一真数据锚点**（73/7/80 对照批次 28）

## v0.1.1（已发布，tag `v0.1.1`）

- [架构增量](v0.1.1/architecture.md) —— 判定四档细分 / **判定态与封顶态解耦**（`is_capped` 第三态）/ 内嵌图提取链路 / `.doc` 转换链路 / §5 公共组件分层约定 / §6 部署形态（同域托管+容器化）/ §3.4 评分信息完整性（P-029）
- [任务拆解](v0.1.1/task-breakdown.md) —— Step 9~14，每步标注 FR·AC；全部完成
- [降耦清单](v0.1.1/refactor-plan.md) —— A 前端 6 项 / B 后端 5 项 / C 明确不做 9 项 / D 分级；每条带 file:line 证据与验收判据
- [测试策略](v0.1.1/testing-strategy.md) —— L1 新增用例点 + **76 份新基线双栏锚点表**（41 份原锚点保留为历史）
- [发布检查清单](v0.1.1/release-checklist.md) —— 继承 v0.1.0 六项欠账 + v0.1.1 新增验收

## v0.1.0（已发布，tag `v0.1.0`）

- [架构设计](v0.1.0/architecture.md) —— 分层架构 / 批改引擎（双模式编排+工具层）/ 数据模型 / API（毕设论文「系统设计与实现」章节素材源）
- [前端设计](v0.1.0/frontend-design.md) —— 大厂设计调研 + 五页组件映射 + theme tokens
- [开发任务拆解](v0.1.0/task-breakdown.md) —— Step 0~8，每步标注 FR
- [测试策略](v0.1.0/testing-strategy.md) —— AC×18 测试地图 + 41 份回归基准
- [发布检查清单](v0.1.0/release-checklist.md)

技术决策见 [../decision-log.md](../decision-log.md)（引擎=Pydantic AI，D-17；架构=固定计划 Agent 循环，D-13；雨课堂对接=D-28/29/30）。
