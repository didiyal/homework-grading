# v0.1.1 发布检查清单（release-checklist）

> 逐项勾选，全部通过方可发布 v0.1.1。测试依据见 [testing-strategy.md](testing-strategy.md)，降耦依据见 [refactor-plan.md](refactor-plan.md)。
>
> **本清单 = v0.1.0 未签收项的补做 + v0.1.1 新增项**。v0.1.0 已打 tag 发布（`v0.1.0` → `aea40d3`），其[原清单](../v0.1.0/release-checklist.md)保持历史原样不追改。

## A 环境（继承 v0.1.0 欠账）

- [x] `.env.example` 落盘 `workspace/backend/.env.example`：键齐全（`DATABASE_URL` / `DATA_DIR` / `LLM_PROVIDER` / `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` / `LLM_DISABLE_THINKING`），值为占位或空，**无真实 key**
- [x] 根 `README.md` 部署手册：环境要求 → MySQL 初始化 → alembic 迁移 → 后端启动 → 前端构建与静态部署 → data 目录 → 已知约束（含 Docker / 反向代理 / 裸机三种形态）
- [x] venv 与 `requirements.txt` 一致，解释器锁定（坑 #21）
- [x] MySQL 连接通；**`alembic downgrade -1` → `upgrade head` 往返演练通过**（详见下方备注「迁移演练」）
- [ ] LLM key 经环境变量注入（未硬编码、未入库）；GLM 端点连通冒烟通过
- [x] `data/uploads` / `data/outputs` 可写，磁盘余量 ≥1GB
- [x] **uvicorn `--workers 1` 硬约束**写入 README（进程内 `_ACTIVE` 防双开 + daemon 线程模型，多 worker 会双开批改线程）
- [x] 零鉴权 + CORS `allow_origins=["*"]` **仅限内网**，README 明写「不得公网裸奔」，v0.2 加 token 门
- [x] 前端 `dist` 静态部署验证：`vite build` 产物由 FastAPI 同域托管（`/` → index.html、`/api/*` → JSON、`/batches/{id}/results` → SPA 回落 200、`/assets/*.js` → 3.7MB 正常）；六页冒烟通过

## B 功能验收（v0.1.0 AC 全量抽验）

- [ ] AC-V010-01~04：上传校验与批次门
- [ ] AC-V010-05~07：对账与契约二次确认（含维度调整可见）
- [ ] AC-V010-08~09, 13a：进度全程 / 失败隔离 / 完成跳转
- [ ] AC-V010-10~14：判定分层 / 仓库核查 / **读图（含内嵌图，v0.1.1 扩展）** / 评分兜底 / 多份合并
- [ ] AC-V010-15~17：高亮与改分留痕 / 三 Sheet 导出 / 统计一致

## C v0.1.1 新增验收

- [ ] **AC-V011-01** 内嵌图：含内嵌仓库地址截图的 docx 不被判「无仓库」；清空内嵌图后判「有报告·无仓库地址」
- [ ] **AC-V011-02** 判定细分：≥800 字无链接 → 「有报告·无仓库地址」不封顶 + 进复核；<200 字无链接 → 「内容极少」封顶；≥800 字有链接 → 正常态；报告类下无仓库类标注
- [ ] **AC-V011-03** `.doc`：李海琦场景正文可打分、`doc_status` 不显示「格式未解析」；损坏 doc 兜底封顶不中断
- [ ] **76 份锚点复现**（批次 26）：解析 76 起、URL ≥69、封顶数与复核行数按 [testing-strategy.md §3](testing-strategy.md) 的实施后实测值核对
- [ ] 全量 `pytest` 通过（原 178 条断言零修改 + v0.1.1 新增用例）
- [ ] 降耦后六页实测通过（[refactor-plan.md](refactor-plan.md) 验收清单全勾）

## D 一致性

- [ ] 版本号四处同步：`ROADMAP.md` ↔ `product/current.md` ↔ `development/current.md` ↔ `docs/README.md`
- [ ] product v0.1.1 每条 FR 有对应 AC；每条「取代」标注的旧编号在 `product/v0.1.0/` 中确实存在
- [ ] CHANGELOG v0.1.1 条目完整（新增/变更/修复/**已知问题**）
- [ ] decision-log 无未落档的本版决策
- [ ] memory/board.md 覆盖重写、pipeline P 卡归档、pitfalls 新增条目落盘

## E 发布物

- [ ] CHANGELOG「已知问题」节：LLM 非确定性评分波动、串行批改耗时上限（76 份 ~20 分钟）、零鉴权仅内网、`.doc` 转换依赖本机工具
- [ ] 回滚方案：`alembic downgrade` + 上一版 tag `v0.1.0` 可用
- [ ] 打 tag `v0.1.1`（annotated）并推送 GitHub（SSH 通道）

## F 签收

- [ ] 用户试用确认（合作老师口径）
- [ ] PM 核销 [refactor-plan.md](refactor-plan.md) 与 [task-breakdown.md](task-breakdown.md) 全部 Step

## 备注

（迁移往返演练输出、76 份实测结果、遗留问题记于此）
