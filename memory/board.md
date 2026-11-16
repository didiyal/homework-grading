# board — 当前态看板（覆盖式快照，2026-11-16）

> 整体重写、不追加历史。本文件 ≤100 行。历史看 pipeline.md 与 archive/。

## 项目一句话

由作业批改 skill 扩展的真实产品（兼容毕设）：上传式批量批改起步，逐步接入雨课堂与学情分析。毕设题目《基于多模态大模型与智能Agent的课程作业批改学情分析系统设计与实现》（导师林瑞，2026-11-06 系主任通过）。

## 当前阶段

**v0.1.0 前后端全量完成 → 转入「E2E 收口 + Step9 回归 + 任务书/开题推进」**。

## 角色分工（2026-11-12 用户定，长期）

| 角色 | 承担者 | 职责 |
|---|---|---|
| 项目经理 + 技术负责人 | **ZCode 主会话** | 论文全流程管理、需求对接与文档设计、代码审查（对照 FR/AC）、任务拆解与指派 |
| 开发实现 | **被指派的 agent**（Agent tool 子代理/其他会话） | 按卡写码，产出对照 AC 验收 |
| 决策者 | 用户（刘迪龙） | 拍板、验收、对外提交 |

铁律：主会话不亲手写开发代码；开发任务 = pipeline 建卡（带 AC）→ 指派 → 审查 → 回写状态。

## 里程碑

- [x] 需求挖掘 5 轮问答，19 条决策落档 decision-log（D-01~D-19a，2026-11-11~15）
- [x] docs 四层体系 + memory 协作区 + AgentMemory 总库登记
- [x] v0.1.0 范围定稿（skill 界面化）+ 引擎架构（固定计划 Agent 循环，D-13）
- [x] product 三件套（FR×23/AC×18，含 D-16 评审修订）
- [x] development 五份（architecture/task-breakdown/testing-strategy/release-checklist/frontend-design）
- [x] 任务书两字段草稿（课题概述对齐导师口径 + 文献 15 篇双路核实）
- [x] 科研工具链就绪（paper-search-pro 满血 + 中文三件套 + pubscholar 渠道）
- [x] 后端 Step 0~7 全量 + E2E 真批改 11 项全通（#373，152→166 tests）
- [x] 后端架构审查（P0 修补卡已实施验收：批次 list/delete/rename + 自动对账）
- [x] 前端六页全量 + 浏览器实测（#389，antd 5.29.3 + pro-components 2.8.10）
- [ ] 用户提交任务书（材料已备）
- [ ] 开题报告（academic/ 下一步，从 PRD+文献提炼）
- [ ] v0.1.0 收口：P-007 修复 → E2E 全链路 → Step9 41 份回归 → release-checklist

## 下一步

1. P-007 后端小卡（done 批次 progress 0/0，半天内）→ 指派 agent。
2. v0.1.0 E2E 全链路（前端六页 × 真后端，含契约 PUT 真 LLM）→ release-checklist 收口。
3. Step9 41 份实测回归（P-008，需老师真实提交包与花名册）。
4. 任务书提交 + 开题报告（可指派 agent 初稿，负责人审）。
