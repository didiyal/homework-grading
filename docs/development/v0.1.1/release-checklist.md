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

> 说明：v0.1.0 的 B 组 AC 已在 v0.1.0 发布轮签收（见 [../v0.1.0/release-checklist.md](../v0.1.0/release-checklist.md)）；此处只验 v0.1.1 改动**未破坏**既有 AC，依据 = 215 passed 回归 + 六页实测 + 批次 26 真实数据回放。

- [x] AC-V010-01~04：上传校验与批次门 —— 215 passed 回归覆盖（upload/batches 集成测试）
- [x] AC-V010-05~07：对账与契约二次确认（含维度调整可见）—— 回归 + 六页实测（契约页「已确认」态渲染正常）
- [x] AC-V010-08~09, 13a：进度全程 / 失败隔离 / 完成跳转 —— 回归 + 六页实测（进度页 77/77、失败 0、完成 Result 与 CTA）
- [x] AC-V010-10~14：判定分层 / 仓库核查 / **读图（含内嵌图，v0.1.1 扩展）** / 评分兜底 / 多份合并 —— `test_doc_status.py` 36 用例 + `is_capped` 真值表 12 status × 3 mode 逐项核对
- [x] AC-V010-15~17：高亮与改分留痕 / 三 Sheet 导出 / 统计一致 —— 结果页 76 行渲染 + 统计页 75/1/93/60/85.4/7 与结果页一致 + 导出接口 200/45913B/RFC5987 正确

## C v0.1.1 新增验收

- [x] **AC-V011-01** 内嵌图（**部分签收**）：真实文件实测落盘 10 张 PNG（马林峰 866KB docx）；URL 回灌→重判路径单测通过（stub vision 返回含 gitee 链接 → 轨迹两次 `doc_status`、最终「报告+仓库(未核验)」）。**未做**：真 vision 端点端到端（需重批，见下条）
- [x] **AC-V011-02** 判定细分：①≥800 原始长度无链接 → 「有报告·无仓库地址」`capped=False`（真实数据回放：覃祯獒 raw 2823 / 剥净中文 746 实测不封顶）②<200 无链接 → 「内容极少」封顶 ③≥800 有链接 → 正常态 ④报告类无仓库类标注 ⑤构造「raw≥800 但中文<800」样本仍不封顶 —— 五项全过
- [x] **AC-V011-03** `.doc`：李海琦真实 226KB 文件（实为 docx 改名）解析出 4932 字 + 仓库链接 → 正常态；损坏 doc 三条用例（伪造字节被签名门拒 / 工具缺失 / 转换失败）均不中断且判「格式未解析」封顶
- [ ] **76 份锚点复现**（批次 26）：**未做**——需全量重批（真 LLM，约 20 分钟）。当前库内仍是 v0.1.0 口径数据（封顶 7 / 复核 7），与 v0.1.1 预期（封顶 2）不同
- [x] 全量 `pytest` 通过：**215 passed**（原 178 条断言零修改，`git diff -U0 tests/` 删除行只有 8 条 `score_one` 补参）
- [x] 降耦后六页实测通过：批次列表 / 上传 / 契约 / 进度（done 回看）/ 结果（76 条）/ 统计 —— 六页逐页截图核验

## D 一致性

- [x] 版本号四处同步：`ROADMAP.md` ↔ `product/current.md` ↔ `development/current.md` ↔ `docs/README.md` 均为 v0.1.1
- [x] product v0.1.1 每条 FR 有对应 AC；每条「取代」标注的旧编号（FR-14/15/16）在 `product/v0.1.0/` 中确实存在
- [x] CHANGELOG v0.1.1 条目完整（新增/变更/修复/**已知问题** 六条）
- [x] decision-log 无未落档的本版决策（D-2026-11-20-20/21/22、D-2026-11-21-23、D-2026-11-23-24/21 已追加）
- [x] memory/board.md 覆盖重写、pipeline P 卡更新、pitfalls 新增 3 条落盘

## E 发布物

- [x] CHANGELOG「已知问题」节：LLM 非确定性评分波动、串行批改耗时上限（76 份 ~20 分钟）、零鉴权仅内网、`.doc` 转换依赖本机工具、`--workers 1` 硬约束、前端两处视觉瑕疵
- [x] 回滚方案：`alembic downgrade` 往返演练通过（临时库实测，见备注）+ 上一版 tag `v0.1.0` 可用
- [ ] 打 tag `v0.1.1`（annotated）并推送 GitHub（SSH 通道）—— **待 76 份锚点复现后执行**

## F 签收

- [ ] 用户试用确认（合作老师口径）
- [ ] PM 核销 [refactor-plan.md](refactor-plan.md) 与 [task-breakdown.md](task-breakdown.md) 全部 Step —— Step 9~12 已核销，Step 13 已完成本地部分、Step 14 待做

## 备注

### 迁移往返演练（2026-11-23）

在**临时库 `grading_migtest`** 上做（生产库 `grading_v01` 未触碰）：

```text
upgrade head    → f2320ae1b802 (initial ten tables) → 6cc0202c4864 (students status column)
downgrade -1    → 6cc0202c4864 -> f2320ae1b802
验证            → students 列 = [id, batch_id, sid, name, created_at]（status 已删），表数 11
upgrade head    → f2320ae1b802 -> 6cc0202c4864（status 列恢复）
清理            → DROP DATABASE grading_migtest
```

**为什么不在生产库演练**：`6cc0202c4864` 的 downgrade 会 `drop_column('students', 'status')`，生产库批次 26 的 77 条对账状态会全部丢失。

### 服务器部署（2026-11-23，已拆除）

镜像 `grading:v0.1.1`（384MB）在目标机构建成功并跑通（容器 healthy / 卷挂载 / alembic head / `/api/batches` 查出批次 26 全量 76 份），随后按用户要求拆除（D-2026-11-23-25）。详见 CHANGELOG。**部署产物保留在仓库**，随时可重建；注意云服务器需单独放行安全组端口。

### 76 份实测（待重批反填）

批次 26 当前库内为 v0.1.0 口径（封顶 7 / 复核 7）。v0.1.1 预期：封顶 7 → 2（仅李旺旺、王星月「仅主页」），「报告+仓库(未核验)」69 → 70（马林峰），复核清单预计仍 7 行（覃/黄/田 进复核但不封顶）。重批后把实测值反填 [testing-strategy.md §3](testing-strategy.md) 并记 CHANGELOG。

## 备注

（迁移往返演练输出、76 份实测结果、遗留问题记于此）
