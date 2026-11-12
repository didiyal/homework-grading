# board — 当前态看板（覆盖式快照，2026-11-12）

> 整体重写、不追加历史。本文件 ≤100 行。历史看 pipeline.md 与 archive/。

## 项目一句话

由作业批改 skill 扩展的真实产品（兼容毕设）：上传式批量批改起步，逐步接入雨课堂与学情分析。毕设题目《基于多模态大模型与智能Agent的课程作业批改学情分析系统设计与实现》。

## 当前阶段

**v0.1.0 文档期收尾**：product 契约（FR×23/AC×18）+ development 四份（architecture/task-breakdown/testing-strategy/release-checklist）均已成稿，待用户审阅后进入开发实施。

## 里程碑

- [x] 需求挖掘 5 轮问答，18+ 条决策落档 decision-log（2026-11-11~12）
- [x] docs 四层体系骨架建立（2026-11-12）
- [x] v0.1.0 范围定稿：skill 界面化上传式批改，雨课堂后移 v0.2.0（D-07~12）
- [x] 批改引擎架构定案：固定计划 Agent 循环（D-13）
- [x] product 三件套 + 用户 3 条评审修订（D-16）
- [x] 项目协作记忆区 memory\ + AgentMemory 总库登记（D-15）
- [x] 引擎选型定案：Pydantic AI（D-17，Pi=TS 不可用/LangGraph 备选）
- [x] development/v0.1.0 四份文档（architecture/task-breakdown/testing-strategy/release-checklist）
- [ ] 用户审阅 development 文档 → 开发实施启动
- [ ] v0.1.0 开发实施（Step 0~8）

## Agent 分工

| Agent | 职责 | 状态 |
|---|---|---|
| ZCode（主会话） | 主执行：需求/文档/实现，任务 #353 | 待用户审阅 development 文档 |
| 其他 Agent | 未派活 | — |

## 下一步

1. 用户审阅 development 四份（重点 architecture.md）。
2. 审阅通过 → 排期 Step 0~8 开发实施（可在本会话或新会话）。
3. 独立待办：服务器 MySQL 盘点清理（Step 0 前，P-003）。
