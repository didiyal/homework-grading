# pipeline — 活跃任务卡（完成即迁 archive/，上限 20）

> 卡片格式：id / 任务 / owner / 状态 / 产出落点 / 备注（≤1 条）。完成卡迁 `archive/2026-11.md`。

| id | 任务 | owner | 状态 | 产出落点 | 备注 |
|---|---|---|---|---|---|
| P-002 | v0.1.0 development 四份文档 | ZCode | 待用户审阅 | docs/development/v0.1.0/ | architecture 为论文素材源，审后进 Step 0 |
| P-003 | 服务器 MySQL 盘点清理 | 待派 | 待命 | memory/pitfalls.md 记坑 | Step 0 前独立做 |
| P-004 | 后端 Step 0~4（骨架/上传/花名册/工具层/LLM 契约） | ZCode 指派 | 卡1~5 全部验收通过 | backend/（5 commits） | #373；106 passed；封顶兜底专项全绿；依赖冲突已锁版（pydantic-ai-slim 1.0.18/openai 2.14.0/otel 1.43.0）；GLM 真 key 待 Step 5 验收轮给 |
