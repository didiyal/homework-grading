# pipeline — 活跃任务卡（完成即迁 archive/，上限 20）

> 卡片格式：id / 任务 / owner / 状态 / 产出落点 / 备注（≤1 条）。完成卡迁 `archive/2026-11.md`。

| id | 任务 | owner | 状态 | 产出落点 | 备注 |
|---|---|---|---|---|---|
| P-002 | v0.1.0 development 四份文档 | ZCode | 待用户审阅 | docs/development/v0.1.0/ | architecture 为论文素材源，审后进 Step 0 |
| P-003 | 服务器 MySQL 盘点清理 | 待派 | 待命 | memory/pitfalls.md 记坑 | Step 0 前独立做 |
| P-004 | 后端 Step 0~7 全量（骨架/上传/花名册/工具层/LLM/执行循环/改分/导出） | ZCode 指派 | ✅ 完成（152 passed；Step8 E2E 真批改 11 项全通；ARK key 已配） | backend/（8 commits） | #373；修补卡 D-19/D-19a（max_tokens+禁思考，306s→8.5s）；41 份回归留 Step9 或前端后 |
