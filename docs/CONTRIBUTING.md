# 文档撰写规范

> 本文件是本项目 docs/ 目录的权威撰写指南。规则来源：ctgu-models 四层重构（已两项目验证：ctgu-models、scheduleTools）+ 毕设特有扩展。写 / 改文档前先读此文件。

## 一、四层结构 + 毕设扩展

| 层 | 文件 | 职责 | 粒度 |
|---|---|---|---|
| 路线图 | `ROADMAP.md` | 定大方向、全版本时间线 | 大版本 × 大方向 |
| 更新日志 | `CHANGELOG.md` | 全版本变更明细 | 每条变更 |
| 决策记录 | `decision-log.md` | 需求问答与拍板结论（append-only） | 每条决策 |
| 产品需求 | `product/vX.Y.0/` | 用户可见契约 | 每大版本 |
| 开发交付 | `development/vX.Y.Z/` | 技术实现 | 每版本 |
| 毕设材料 | `academic/` | 开题报告、任务书、论文提纲（从 PRD 提炼） | 按学校节点 |

四层各司其职、互不重复：**ROADMAP 定方向 → CHANGELOG 记全部明细 → decision-log 记为什么这么定 → product 写用户能看见/能验收的契约 → development 写怎么实现 → academic 服务学校流程**。

## 二、目录骨架（版本同构）

```text
docs/
  ROADMAP.md
  CHANGELOG.md
  decision-log.md
  README.md                 文档中心首页：当前状态 + 入口链接
  CONTRIBUTING.md           本文件
  product/
    current.md              → 当前工作大版本
    vX.Y.0/                 大版本：product-overview / functional-requirements / acceptance-criteria
    vX.Y.Z/                 已发布大版本之后的补丁：delta-vX.Y.Z.md（只放增量，声明取代关系）
  development/
    current.md              → 当前工作版本
    vX.Y.Z/
      architecture.md       分层架构 / 引擎设计 / 数据模型 / API（论文「系统设计与实现」章节素材源）
      task-breakdown.md
      testing-strategy.md
      release-checklist.md
      refactor-plan.md      可选：重构/降耦专项清单（逐项 file:line 证据 + 不做清单 + 分级）
  academic/                 毕设材料（开题报告 / 任务书 / 论文提纲等）
```

- **product 每个大版本 3 文件**：概述 / 功能需求 / 验收标准。
- **补丁（v0.1.x）的产品内容落位规则**（2026-11-20 v0.1.1 起生效）：
  - 大版本**未打 tag 发布前**：补丁内容并入该大版本目录（`product/vX.Y.0/`），追加 FR/AC 编号。
  - 大版本**已打 tag 发布后**：后续补丁若含**用户可见行为变化**，单建 `product/vX.Y.Z/`，只放增量文件（`delta-vX.Y.Z.md`），头部声明「未列出的行为仍按 `../vX.Y.0/` 执行」，并对每条变更显式标注「取代 FR/AC-旧编号」。
  - 理由：已发布版本的契约目录是 tag 对应物的历史记录，追改会让 tag 与文档不再一一对应；补丁若只是内部重构（用户不可见），**不进 product 层**，只记 development 与 CHANGELOG。
- **development 每版若干文件**：架构设计 / 任务拆解 / 测试策略 / 发布检查清单（每个版本含补丁各建一目录）。补丁目录的 architecture.md 只写相对上一版的**增量**，不重抄完整架构。architecture.md 是毕设论文「系统设计与实现」章节的素材源，与代码实现同步更新。
- 历史版本目录**保留不删**；新版本照此同构补齐。
- `current.md` ×2 + `README.md` 当前版本号保持一致。

## 三、各层撰写规则

### 1. ROADMAP.md
- 大版本降序：`## 待实现` → `## 已完成`（新→旧）。
- 只定大方向：每版 1–8 条「做了什么方向、为何重要」。
- 不进 ROADMAP：bug 修复、重构、实现细节——下沉 product + CHANGELOG。

### 2. CHANGELOG.md
- 降序，每版本 `## vX.Y.Z - YYYY-MM-DD`；进行中版本标「（进行中，未发布）」。
- 条目分类：`### 新增` / `### 变更` / `### 修复` / `### 移除` / `### 进行中`；一行一变更。

### 3. decision-log.md
- **append-only**：只追加不修改；推翻旧决策 = 新增条目注明「取代 D-xxx」。
- 每条一行式：编号 / 日期 / 议题 / 结论 /（依据）。
- 编号格式 `D-YYYY-MM-DD-NN`。

### 4. product/（用户可见契约）
- **可写**：页面行为、功能描述、用户可验收的行为、对外 Excel 格式。
- **禁止**：内部符号、源码路径、测试产物、QA 记录。
- 三文件分工：overview = 本版本是什么（用户视角）；functional-requirements = `FR-VXYZ-NN` 清单；acceptance-criteria = `AC-VXYZ-NN` 可验收项。

### 5. development/（技术实现）
- 承接 product 移出的全部技术细节（模块划分、接口路径、内部符号、雨课堂接口链路等）。
- task-breakdown.md：按 Step 列文件级改动；testing-strategy.md：验证点与测试记录；release-checklist.md：逐项 `[ ]`。

### 6. academic/（毕设材料）
- 开题报告、任务书、论文提纲等从 product + decision-log 提炼，**不重复展开需求细节**，以链接引用。
- 学校官方模板文件（docx/pdf）原样存放本目录，命名带学校节点（如 `开题报告-模板.docx`）。

## 四、一致性自检

- ROADMAP / CHANGELOG / product 版本号是否对得上；
- decision-log 与 product 契约是否矛盾（矛盾以 decision-log 最新裁决为准，product 需更新）；
- academic 引用的需求点是否在 product 中存在。
