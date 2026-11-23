# 文档中心

本文档目录管理「基于多模态大模型与智能Agent的课程作业批改学情分析系统」的产品需求与开发交付资料（暂用名，见 decision-log.md D-2026-11-12-04）。

## 背景

由研究院期间的作业批改 skill 扩展为真实产品，兼容毕业设计。基础能力：雨课堂扫码登录 → 拉取作业 → 界面配置评分口径 → 批改打分 → 学情分析。详见 [decision-log.md](decision-log.md)。

## 目录说明

```text
docs/
  ROADMAP.md             路线图（大版本降序、大方向）
  CHANGELOG.md           更新日志（全版本明细）
  README.md              文档中心首页
  CONTRIBUTING.md        文档撰写规范
  decision-log.md        决策记录（append-only，历次问答拍板）
  product/               产品需求（用户可见契约，按大版本）
    current.md           当前工作大版本
    vX.Y.0/{product-overview, functional-requirements, acceptance-criteria}.md
  development/           开发交付（技术实现，按每个版本含补丁）
    current.md           当前工作版本
    vX.Y.Z/{architecture, task-breakdown, testing-strategy, release-checklist}.md
  academic/              毕业设计特有材料（开题报告 / 任务书 / 论文提纲）
```

## 文档撰写规范

文档分层、目录骨架、各层撰写规则、内容边界详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 当前状态

- 2026-11-23：**v0.1.1 代码全部实施并验收（215 passed）**——Step 9~11 判定精化三合一（内嵌图 vision / 判定细分+封顶解耦 / `.doc` 解析）+ Step 12 降耦（前端 6 项、后端 5 项，tests 零触碰）+ Step 13 发布收口（`.env.example` / 根 README / downgrade 往返演练 / 同域 dist 托管 / Docker 部署验证后拆除）。剩余：Step 14 的 76 份锚点复现（需全量重批）+ 打 tag `v0.1.1`。
- 2026-11-20：**v0.1.0 已发布**（tag `v0.1.0` → `aea40d3`，已推 GitHub）；转入 v0.1.1。v0.1.1 文档落档：product 增量（FR-V011-01~03 / AC-V011-01~03）+ development 五份（架构增量 / Step 9~14 / 76 份测试基线 / 发布清单 / 降耦清单）。
- 2026-11-16：后端全量实现+真批改 E2E 通过（#373）；后端架构审查通过（P1 批次列表/删除/重命名补卡已拍板）；frontend-design.md 落档（antd 5.29.3 + pro-components 2.8.10，五页映射）。协作态见 `../memory/`。
- 2026-11-12：development/v0.1.0 四份文档完成（architecture / task-breakdown / testing-strategy / release-checklist）；引擎定 Pydantic AI（D-17）。product 三件套已定稿（FR×23 / AC×18，含 D-16 评审修订）。协作态见 `../memory/`。
- 2026-11-12：docs 骨架建立（参照 ctgu-models 四层体系 + 毕设扩展 academic/ 与 decision-log）。
- 仓库参考：`D:\桌面\毕业设计\homework-statistics`（雨课堂接口链路参考，参考后重写）。

## 产品需求文档

**v0.1.1（进行中，增量）**

- [v0.1.1 增量](product/v0.1.1/delta-v0.1.1.md) —— 内嵌图 vision / 判定细分 / .doc 解析（未列出的行为仍按 v0.1.0）

**v0.1.0（已发布，tag `v0.1.0`）**

- [产品概述](product/v0.1.0/product-overview.md)
- [功能需求](product/v0.1.0/functional-requirements.md)
- [验收标准](product/v0.1.0/acceptance-criteria.md)

## 开发交付资料

**v0.1.1（进行中）**

- [架构增量](development/v0.1.1/architecture.md)
- [任务拆解 Step 9~14](development/v0.1.1/task-breakdown.md)
- [降耦清单](development/v0.1.1/refactor-plan.md)
- [测试策略（76 份基线）](development/v0.1.1/testing-strategy.md)
- [发布检查清单](development/v0.1.1/release-checklist.md)

**v0.1.0（已发布）**

- [架构设计](development/v0.1.0/architecture.md)
- [前端设计](development/v0.1.0/frontend-design.md)
- [开发任务拆解](development/v0.1.0/task-breakdown.md)
- [测试策略](development/v0.1.0/testing-strategy.md)
- [发布检查清单](development/v0.1.0/release-checklist.md)

## 决策记录

- [decision-log.md](decision-log.md) — 需求问答与拍板结论（append-only）
