# v0.1.1 降耦重构清单（refactor-plan）

> 本文件是 v0.1.1 第 6 项「代码审查 + 抽取公共组件降低耦合度」的执行清单与验收依据。约定见 [architecture.md §5](architecture.md#5-公共组件分层约定降耦无-fr)。
>
> **性质**：纯重构，行为零变更。**验收纪律**：既有测试断言一条不得修改（允许新增）；任一条既有断言因重构失败 = 行为发生变更 → 回退实现，不许改测试。
>
> 证据行号基准：2026-11-20 审查时的代码状态（v0.1.0 @ `493edd5`）。实施时行号可能因前序 Step 9~11 的改动漂移，以 `grep` 定位为准。

## A 前端抽取（`workspace/frontend/src/`）

### A1 `hooks/useBatchStatus.ts`（P0）

**现状**：同一段 effect 三页逐字重复，连注释都一样。

| 位置 | 内容 |
|---|---|
| `pages/ContractPage.tsx:99-110` | `useState<string \| null>` + `get<BatchDetail>('/api/batches/${id}')` → `setBatchStatus(data.status)` |
| `pages/ResultsPage.tsx:78-89` | 逐字相同 |
| `pages/StatsPage.tsx:28-39` | 逐字相同 |

**抽取**：

```ts
export function useBatchStatus(batchId: string | number | null | undefined): {
  status: BatchStatus | null
  loading: boolean
  reload: () => Promise<void>
}
```

- 失败静默（StepBar 退化为仅前序可点，v0.1.0 既有口径）；
- 返回类型用 `BatchStatus`（`api/types.ts:7`）而非 `string`，消灭手写状态字面量；
- **`pages/ProgressPage.tsx:240` 不改用本 hook**：它取 `progress?.status`（轮询响应更新鲜），见 §C-2。

**收益**：删 3 段重复 effect；每页挂载少一次冗余往返（UploadPage 例外，它从 `/api/batches/{id}` 顺带拿 materials，需保留 detail 拉取，见 §C-5）。

### A2 `shared/errorMessage.ts` + `ErrorCode`（P0）

**现状**：`err instanceof Error ? err.message : 'xxx失败'` 22 处跨 6 文件；`ApiError`（`api/client.ts:9-19`）已导出但 6 页无一处 import。

| 文件 | 处数 | 行号 |
|---|---|---|
| `UploadPage.tsx` | 5 | 168, 196, 249, 344, 424 |
| `ContractPage.tsx` | 3 | 121, 189, 237 |
| `ProgressPage.tsx` | 2 | 91, 114（同一 fallback 文案重复两次） |
| `ResultsPage.tsx` | 6 | 101, 113, 153, 258, 306, 369 |
| `StatsPage.tsx` | 2 | 48, 66 |
| `BatchListPage.tsx` | 4 | 144, 179, 208, 234（「重命名失败」重复两次） |

**抽取**：

```ts
// shared/errorMessage.ts
export function errText(err: unknown, fallback: string): string
export function isApiErrorCode(err: unknown, code: ErrorCode): boolean

// shared/constants.ts
export const ErrorCode = {
  contractNotConfirmed: 'contract_not_confirmed',
  batchAlreadyRunning: 'batch_already_running',
  submissionFileMissing: 'submission_file_missing',
  scoreOutOfRange: 'score_out_of_range',
  invalidBatchName: 'invalid_batch_name',
  materialsMissing: 'materials_missing',
} as const
export type ErrorCode = (typeof ErrorCode)[keyof typeof ErrorCode]
```

**同时消灭逃逸断言**：`pages/ProgressPage.tsx:150` 的 `const apiErr = err as Error & { code?: string }` 改为 `err instanceof ApiError` + `isApiErrorCode(err, ErrorCode.contractNotConfirmed)`（:151）与 `ErrorCode.batchAlreadyRunning`（:154）。原写法拼错错误码编译期不报、运行期静默落到 else 分支。

### A3 `api/batches.ts` 端点层 + `exportBatchXlsx`（P0）

**现状**：`api/client.ts` 只有动词级封装，全部业务 URL 在页面手拼约 26 处；同一条 `/api/batches/{id}/stats` 在 `ResultsPage.tsx:97` 与 `StatsPage.tsx:45` 各写一遍；导出逻辑 13 行逐字重复两份。

| 重复点 | 位置 |
|---|---|
| 导出 xlsx | `ResultsPage.tsx:298-310` / `StatsPage.tsx:58-70`（文件名模板 `批改结果-` 两处同写） |
| 导出按钮形态 | `ResultsPage.tsx:316-327` / `StatsPage.tsx:133-141` |
| `downloadFile` 未传 `preferDisposition` | 两处导出都传默认 `false`，而作业下载传 `true`（`ResultsPage.tsx:254`）——不一致 |

**抽取**（每个后端端点一个强类型函数）：

```ts
// api/batches.ts
export function getBatch(id): Promise<BatchDetail>
export function getBatchList(status?): Promise<Batch[]>
export function getStats(id): Promise<Stats>
export function getResults(id): Promise<ResultRow[]>
export function getReview(id): Promise<ReviewItem[]>
export function startBatch(id): Promise<{ status: BatchStatus }>
export function exportBatchXlsx(id, batchName?): Promise<void>   // preferDisposition=true
```

`exportBatchXlsx` 内统一文件名模板 `批改结果-${batchName ?? `批次${id}`}.xlsx` 并传 `preferDisposition=true`（后端已有 RFC5987 头，见 §B3）——顺手修掉 A3 的不一致。

### A4 `hooks/usePolling.ts`（P1）

**现状**：`ProgressPage.tsx` 有**两条启动路径**，`2000` 硬编码两处，其中一条漏前置：

| 位置 | 问题 |
|---|---|
| `:96-100` | `startPolling()`：`stopPolling → pollOnce → setInterval(2000)`（正确路径） |
| `:103-112` | 首进 effect **绕过** `startPolling`，自己 `setInterval(pollOnce, 2000)` —— 漏 `stopPolling()` 前置；且首拉（`:107`）与 `pollOnce`（`:83`）重复；拉到非 running 时不停表 |
| `:279` | 文案「每 2 秒自动刷新」第三处硬编码 |

**抽取**：

```ts
export function usePolling<T>(fetcher: () => Promise<T>, opts: {
  intervalMs?: number              // 默认 2000
  shouldContinue: (data: T) => boolean
  onData: (data: T) => void
  onError?: (err: unknown) => void
  autoStartOnMount?: boolean
}): { start: () => void; stop: () => void; refresh: () => Promise<void> }
```

`ProgressPage` 的 `:81-129`（约 45 行）压到约 12 行；卸载 `clearInterval` 由 hook 内部统一负责（v0.1.0 §3 红线「卸载必须 clearInterval」不放松）。

### A5 `components/PageState.tsx`（P1）

**现状**：loading/error 快速返回分支在 2 页共 5 处，`PageContainer` 开标签 6 页 11 次。

| 位置 | 形态 |
|---|---|
| `UploadPage.tsx:370-376` | loading：`Spin tip=… margin:'80px auto'` |
| `UploadPage.tsx:377-385` | error：PageContainer + StepBar + 红字 + 重试 |
| `ContractPage.tsx:131-137` | loading：同上，`margin:'80px auto'` 逐字相同 |
| `ContractPage.tsx:138-146` | error：同上，按钮是 `window.location.reload()` |
| `ContractPage.tsx:149-172` | confirmed 态 Result 里又重复一遍 PageContainer + StepBar |

**抽取**：

```tsx
interface PageStateProps {
  title: string
  state: 'loading' | 'error'
  spinnerTip?: string
  error?: string | null
  onRetry?: () => void        // 传了才渲染「重试」
  children?: ReactNode       // error 态额外内容（如 StepBar）
}
```

**顺带修**：`ContractPage.tsx:143` 的 `window.location.reload()` 退路 → 改为重新拉契约的 loader（整页重载绕过 router、丢失已填表单，且重载并不能修好真实原因）。这是 A5 唯一的**可见行为变化**，属于修 bug（用户实测曾报「点击没反应」类问题），记入 CHANGELOG「修复」。

### A6 `BatchListPage` 重命名去重（P1，同文件自重复）

| 位置 | 内容 |
|---|---|
| `BatchListPage.tsx:194-210` | Modal `onOk`：`trim → 非空校验 → patch → success → reload → catch` |
| `BatchListPage.tsx:221-236` | Input `onPressEnter`：同一段逻辑 |

**抽取**：`const doRename = useCallback(...)`，两处共用；约减 14 行，零风险。

---

## B 后端抽取（`workspace/backend/app/`）

### B1 `app/repo.py`——404 单源（P0）

**现状**：同一函数在两个 router 各写一份，另有手写同款。

| 位置 | 形态 |
|---|---|
| `routers/batches.py:54-58` | `_get_batch_or_404(db, batch_id)` |
| `routers/contracts.py:56-60` | `_get_or_404(db, batch_id)`（逐字相同的实现，仅函数名不同） |
| `routers/uploads.py:43-46` | 内联 `db.get(Batch, ...)` + 404 |
| `routers/uploads.py:125-127` | 内联同款 |
| `routers/export.py:32-34` | 内联同款 |
| `services/grading_runner.py:76-78` | 同款（服务层，非路由） |
| `routers/results.py:37-41` | `_grade_or_404`（Grade 版，单处） |
| `routers/roster.py:26-28` | `db.get(Roster, ...)` 内联 404 |

**抽取**：

```python
# app/repo.py
def get_batch_or_404(db: Session, batch_id: int) -> Batch
def get_grade_or_404(db: Session, grade_id: int) -> Grade
def get_roster_or_404(db: Session, roster_id: int) -> Roster
```

**约束**：repo 层**只做「取或 404」**。`uploads.py:43` 的「不传 batch_id 则新建批次」属业务语义 → 保留在 `_get_or_create_batch` 内，内部改为调 `get_batch_or_404`（或显式 `db.get` + 新建分支），**不要把建批次逻辑塞进 repo**。

`routers/batches.py` 的 `_get_batch_or_404` 与 `contracts.py` 的 `_get_or_404` 删除后，前者对 `_VALID_STATUSES`、`_GATE_ITEMS` 无影响。

### B2 `app/constants.py`——状态与分数常量（P0）

**现状**：Batch 状态字面量散落 6 处，状态机无常量模块（Grade 状态却有 `review.py:20-21`）。

| 位置 | 字面量 |
|---|---|
| `routers/batches.py:38` | `_VALID_STATUSES = ("pending", "running", "done", "interrupted", "failed")` |
| `routers/batches.py:177` | `batch.status == "running"` |
| `services/grading_runner.py:36` | `STARTABLE = ("pending", "interrupted", "done")` |
| `services/grading_runner.py:104` | `batch.status == "running"` |
| `services/grading_runner.py:116` | `batch.status = "running"` |
| `services/grading_runner.py:178` | `filter(Batch.status == "running")` |
| `routers/uploads.py:136` | `batch.status == "running"` |
| `routers/results.py:34` | `SCORE_MIN, SCORE_MAX = 0, 100` |
| `engine/llm/scoring.py:96` | `base_score = int(... or 60)` 硬编码默认 60 |
| `services/review.py:20-21` | `GRADE_DONE` / `GRADE_FAILED` |

**抽取**：

```python
# app/constants.py
class BatchStatus:
    PENDING = "pending"; RUNNING = "running"; DONE = "done"
    INTERRUPTED = "interrupted"; FAILED = "failed"
    ALL = (PENDING, RUNNING, DONE, INTERRUPTED, FAILED)
    STARTABLE = (PENDING, INTERRUPTED, DONE)   # 重批语义（2026-11-19 用户拍板）

class GradeStatus:
    DONE = "done"; FAILED = "failed"; PENDING = "pending"

SCORE_MIN, SCORE_MAX = 0, 100
BASE_SCORE_DEFAULT = 60
```

- `services/review.py:20-21` 的 `GRADE_DONE/GRADE_FAILED` 改为从 constants re-export（`review.py` 仍导出这两个名字，兼容 `stats_report.py:20` 的 import，**不改调用方**）——这样既有测试不动。
- Python 用 `class` 而非 Enum：项目大量 `== "running"` 比较与 DB 字符串直接存取，Enum 会引入 `.value` 转换噪声。类常量既提供了单一名（grep 可查），又与现有类型无缝。

### B3 `app/services/file_response.py`——RFC5987 单源（P1）

**现状**：两份逐字相同的 `Content-Disposition` 构造。

| 位置 | 内容 |
|---|---|
| `routers/export.py:39-49` | `FileResponse` + `filename="grading-{id}.xlsx"; filename*=UTF-8''{quote(name)}` |
| `routers/results.py:212-221` | 同构造，仅 ascii_fallback 不同 |

**抽取**：

```python
def attachment_response(
    path: Path,
    ascii_fallback: str,
    media_type: str | None = None,
) -> FileResponse
```

内部统一拼 `attachment; filename="{ascii_fallback}"; filename*=UTF-8''{quote(path.name)}`。两处调用点改一行。

### B4 `batches.py` materials dict 单源（P1）

| 位置 | 内容 |
|---|---|
| `routers/batches.py:112-116` | 列表行内 `materials` 三元组 |
| `routers/batches.py:135-139` | 详情内 `materials` 三元组 |

**抽取**：`_materials_dict(batch) -> dict` 私有函数（同文件内），两处调用。若认为放 `repo.py` 更合适则放 repo（这是**纯投影**，不是业务规则）。

### B5 `services/storage.py` data 根单源（P1）

| 位置 | 重复表达式 |
|---|---|
| `services/storage.py:53-56` | `root = Path(get_settings().data_dir); if not root.is_absolute(): root = Path(__file__).resolve().parent.parent.parent / root` |
| `services/storage.py:119-123` | 同款（`resolve_data_path`） |
| `services/storage.py:128-131` | 同款（`batch_output_dir`） |

**抽取**：

```python
def _data_root() -> Path:
    """data_dir 绝对化（相对路径锚定 backend/，与 config.BASE_DIR 同基准）。"""
```

三处改为 `root = _data_root()`。注意 `config.ensure_data_dirs`（`config.py:48-52`）也做了同样的推导但基准不同（`BASE_DIR / root` vs `parent.parent.parent / root`）——**两者实际等价**（`BASE_DIR` = `app/..` = backend/，`parent.parent.parent` 从 `services/` 数三层也是 backend/）。实施时确认等价后再统一，或在 config 侧也改用共同 helper（放 `config.py` 更合适，`storage.py` 从 config import）。

---

## C 明确不做（防过度抽取）

| # | 不做 | 原因（有证据） |
|---|---|---|
| C1 | **三套状态 Tag 映射不合并** | 枚举域不同：`BatchListPage.tsx:27-33`（批次 5 态）/ `ResultsPage.tsx:42-58`（成绩行 4 态，含 `base_only` 与 `machine_score !== final_score` 业务判定）/ `ProgressPage.tsx:203-210`（学生进度 3 态）。合并会产生巨型 switch 且新状态无处安放。可共享的仅 `批改失败` 红 Tag 一处（约 4 行），收益不抵抽象成本 |
| C2 | **`ProgressPage` 不接 `useBatchStatus`** | 它用 `progress?.status`（`:240`）驱动 StepBar——轮询数据比 `GET /api/batches/{id}` 更新鲜（batch detail 变 done 时 progress 早已 done）。语义更好，不是不一致 |
| C3 | **`AntdApp.useApp()` 不封装** | AntD 要求必须在 `<AntdApp>` 上下文内调用（`main.tsx:63`），模块级无法预取；包一层 hook 反而每页仍要传 message |
| C4 | **ProTable 列定义不整体组件化** | 每页列是业务语义主体（`sorter`/`fixed:'right'`/`rowClassName`/`request`），且 `ProColumns` 与 `ColumnsType` 两套泛型（`ResultsPage.tsx:33` vs `:24`）无法统一包装。只抽学号/姓名小工厂（P2，本期不做） |
| C5 | **`UploadPage` 串行链不动** | `uploadChainRef`（`:150`）+ `batchIdRef`（`:141`）是「三份材料必落同一批次 + 消灭 MySQL 死锁 1213」的防线，注释记录了两次真实事故（`:142-149`）。抽取会把 ref/state 时序耦合外移，风险远大于收益 |
| C6 | **`ResultsPage.css` 的 `.base-only-row` 保留** | `ProTable.rowClassName` 只能给 `<tr>` 加类名，AntD 无 `onRow` 给 `<td>` 上色能力（`ResultsPage.css:2` 是 `.base-only-row > td`）。CSS 是唯一可达方式 |
| C7 | **StepsForm submitter / Modal.confirm 不抽 `confirmAsync()`** | 3 处形态各不相容：`ContractPage.tsx:241-264` 走 `props.onSubmit`、`:218-227` 手动包 Promise、`ProgressPage.tsx:132-166` 用 `onOk: async`。抽出来只覆盖 1 处 |
| C8 | **`ProgressPage.tsx:42` 的 `'success'\|'processing'\|'error'` 不改业务枚举** | 这组是 AntD Tag `color` 的语义色名被复用为行状态，不是 `BatchStatus`；改成业务枚举牵动 `:175,179,190` 三处构造，纯改名无耦合收益 |
| C9 | **单行 `Tooltip + Paragraph ellipsis rows:2` 不抽 `EllipsisCell`** | 仅 2 处（`ResultsPage.tsx:209-215,221-227`），组件只在单页用，性价比低（P2，本期不做） |

## D 分级与执行序

| 级别 | 项 | 新增文件 | 修改文件 | 预估行数 |
|---|---|---|---|---|
| **P0** | A1 `useBatchStatus` | 1 | 3（Contract/Results/Stats） | −12 |
| **P0** | A2 `errText` + `ErrorCode` | 2 | 7（6 页 + client/constants） | ±0（22 处单点化） |
| **P0** | A3 `api/batches.ts` + `exportBatchXlsx` | 1 | 6 | −20 |
| **P0** | B1 `app/repo.py` | 1 | 6（batches/contracts/uploads/export/results/roster） | −8 |
| **P0** | B2 `app/constants.py` | 1 | 5（batches/grading_runner/uploads/results/review→re-export） | −10 |
| **P1** | A4 `usePolling` | 1 | 1（ProgressPage） | −15 |
| **P1** | A5 `PageState` | 1 | 2（Upload/Contract） | −25 |
| **P1** | A6 重命名去重 | 0 | 1（BatchListPage） | −14 |
| **P1** | B3 `file_response.py` | 1 | 2（export/results） | −12 |
| **P1** | B4 `materials_dict` | 0 | 1（batches） | −6 |
| **P1** | B5 `_data_root` | 0 | 1（storage） | −8 |
| **P2（不做）** | `sidCol/nameCol` 工厂、`DEFAULT_PAGE_SIZE`、`types.ts` 去重（`Materials`/`MaterialKind`/`ContractFormValues extends`）、`EllipsisCell`、`FailedTag`、路由构造集中 | 3 | 5 | −30 |

**执行序**：P0 五项 → 跑全量测试（必须 178 + 新增全绿）→ P1 六项 → 再跑全量 → 前端 build + 六页实测 → PM 逐项核销本表。

**合计**（P0+P1）：新增 9 文件、修改约 20 文件、净减约 140 行，删除 8 处重复实现（404 单源 / RFC5987 单源 / materials 单源 / data 根单源 / 批次状态拉取 / 错误文案 / 导出逻辑 / 轮询启停）。

## 验收清单（PM 逐项打勾）

- [ ] `pytest` 全绿，且原 178 条断言一条未改（`git diff` 核对测试文件无删改，只允许新增）
- [ ] `tsc --noEmit` 通过
- [ ] `vite build` 通过
- [ ] 六页浏览器实测：上传（含删除重传）/ 契约（含三步提交）/ 进度（含轮询与重批）/ 结果（含改分与下载）/ 统计 / 批次列表（含重命名与删除）
- [ ] A1~A6、B1~B5 逐项核销（本文件行号可回查）
- [ ] `grep -rn "'/api/" frontend/src/pages` 结果为空（URL 全部收进端点层；`StepBar.tsx` 的路由构造除外）
- [ ] `grep -rn '"running"' backend/app` 只命中 `constants.py`
- [ ] `grep -rn "Content-Disposition" backend/app` 只命中 `file_response.py`
