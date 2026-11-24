# v0.2.0 测试策略（delta）

> 分层沿用 v0.1.1（[../v0.1.1/testing-strategy.md](../v0.1.1/testing-strategy.md)）：L1 纯函数 / L2 组件 / L3 轨迹与 API / L4 真数据锚点。本文只写增量。

## 1. 新增测试面

- **L1/L2（全 mock，不打真接口）**：`yuketang` 客户端六端点响应 → **脱敏 fixtures**（探查实测样例截取：结构保真、user_id/姓名/学号替换为样例值；不含任何 cookie/凭证字段）。断言点：字段映射、type=5 过滤、exam_id==courseware_id、缺交并差计算（page-students − subj_user_list）、失效检测 → `AppError("yuketang_session_expired")`、加密存取往返（Fernet）。
- **L3（轨迹）**：导入管线轨迹断言（照 test_planner 按步名等值模式）——`import_start → fetch_roster → download(n) → zip_done → parse → done`；失败重试不产生重复批次。
- **迁移**：`yuketang_sessions`/`batches.source` 迁移临时库往返演练（惯例不变）。

## 2. 真数据锚点（L4）

| 锚点 | 值（探查实测 2026-11-24） |
|---|---|
| 软件工程 04 班 classroom_id | 25560475（80 人） |
| 实验一 exam_id | 2141197（courseware_id 同值，problem_id 100964954，1 道主观题） |
| 提交/缺交 | 73 完成 / 7 未开始 |
| 名单 | page-students 一页全量 80（含学号/行政班） |
| 附件 | fileUrl 直下 docx，端到端 377,935B 验证通过 |

**E2E 导入对照**：导入实验一 → 批次三材料与批次 28（同考试的本地手工数据）对照——提交数 73、名单 80、缺交 7、附件数/命名规则一致；批改流程复用既有 262 基线全绿。

## 3. 纪律（不变项）

- 既有测试断言零删改（新签名默认参数兼容）。
- **真实雨课堂调用只发生在 Step 5 E2E 与 Step 1 扫码实测**，其余全 mock；真调用遵守只读纪律（全 GET，不点批量下载/导出/批改提交）。
- 凭证不入 fixtures/日志/仓库；脱敏样例提交前二次检查。
