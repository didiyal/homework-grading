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
    vX.Y.Z/{task-breakdown, testing-strategy, release-checklist}.md
  academic/              毕业设计特有材料（开题报告 / 任务书 / 论文提纲）
```

## 文档撰写规范

文档分层、目录骨架、各层撰写规则、内容边界详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 当前状态

- 2026-11-12：docs 骨架建立（参照 ctgu-models 四层体系 + 毕设扩展 academic/ 与 decision-log）。product / development 的 v0.1.0 文档待下个任务编写。
- 仓库参考：`D:\桌面\毕业设计\homework-statistics`（雨课堂接口链路参考，参考后重写）。

## 产品需求文档

（待建：product/v0.1.0/）

## 开发交付资料

（待建：development/v0.1.0/）

## 决策记录

- [decision-log.md](decision-log.md) — 需求问答与拍板结论（append-only）
