# v0.1.1 开发任务拆解（task-breakdown）

> 承接 [../v0.1.0/task-breakdown.md](../v0.1.0/task-breakdown.md) 的 Step 0~8（已全部完成）。本文件只列 v0.1.1 新增的 Step 9~14。架构依据见 [architecture.md](architecture.md)，测试口径见 [testing-strategy.md](testing-strategy.md)，降耦逐项清单见 [refactor-plan.md](refactor-plan.md)。
>
> **完成定义** = 对应测试通过 + PM 独立验收（不复信开发 agent 简报）。

## Step 9 内嵌图提取与 vision 联动（FR-V011-01 / AC-V011-01）✅ 已完成（2026-11-20，commit 1467d2d）

先写失败测试，再实现（L1 确定性层）。

| 文件 | 改动 |
|---|---|
| `tests/unit/test_parse_zip.py` | 新增：构造含 `word/media/image1.png` 的 docx → 断言 `build_record` 落盘出图片文件、`rec.file` 含图片 basename；再构造不含 media 的 docx → 断言无新增文件（防回归误提取） |
| `engine/tools/parse_zip.py` | 新增 `_extract_docx_media(path, out_dir)`；`.docx` 分支调用并把 basename 并入 `rec.file`；单图/总量上限常量 |
| `planner/fixed.py` | 步骤 4 之后、步骤 5 之前：`image_desc` 无 URL 时对其跑 `classify_urls`，命中则回灌 `rec_dict['urls']/url` 并**重判一次 `doc_status`**（`_step` 记 `doc_status(rejudge)`） |
| `tests/unit/test_planner.py` | 新增：stub `understand_images` 返回含 gitee 链接的描述 → 断言重判后 `doc_status` 为「报告+仓库(未核验)」、轨迹里有两步 `doc_status` |

**验收**：AC-V011-01（马林峰场景：图里地址被识别为有代码佐证；清空内嵌图后仍判「有报告·无仓库地址」）。

## Step 10 判定细分与封顶解耦（FR-V011-02 / AC-V011-02）✅ 已完成（2026-11-20，commit 1467d2d）

先写失败测试，再实现。

| 文件 | 改动 |
|---|---|
| `tests/unit/test_doc_status.py` | 新增：`不联网` 模式下正文 ≥800 字无 URL → 「有报告·无仓库地址」；<800 字无 URL → 「有报告·无仓库」；`is_capped()` 前者 False、后者 True；`is_normal()` 两者均 False（判定态不变） |
| `engine/tools/doc_status.py` | `_code_category_status` 末支按 `length_tier` 拆两档；新增 `is_capped(status, mode)`；扩模块 docstring 取值语义表 |
| `engine/llm/scoring.py` | `score_one` 新增 `capped: bool` 参数；封顶判据由 `status == "normal"` 改为 `capped` |
| `planner/fixed.py` | 单生循环新增 `capped = is_capped(...)`；调用 `score_one(contract, rec, status_raw, image_desc, capped)`；prompt 用的 `status_arg` 保留判定原文语义 |
| `tests/unit/test_llm.py` | 变更点：既有「非 normal ⇒ 封顶」用例必须仍绿（`capped=True` 路径）；新增 `capped=False` 时 LLM 分数不被覆盖 |

**验收**：AC-V011-02 四样本（≥800 无链接不封顶 / <200 无链接封顶 / ≥800 有链接正常 / 报告类下无仓库类标注）。

## Step 11 `.doc` 格式支持（FR-V011-03 / AC-V011-03）✅ 已完成（2026-11-20，commit 1467d2d；含实施中新增的 OLE2 签名门与改名 docx 嗅探）

先写失败测试，再实现。

| 文件 | 改动 |
|---|---|
| `tests/unit/test_parse_zip.py` | 新增：`.doc` 样本 → 断言正文非空、`parse_note` 不含「格式未解析」；构造损坏 `.doc` → 断言回退「格式未解析」且不抛异常中断 |
| `engine/tools/parse_zip.py` | 新增 `.doc` 分支：antiword → soffice `--convert-to docx` 两级；模块级工具探测缓存；60s 超时；失败兜底沿用原口径 |
| `tests/conftest.py` 或测试夹具 | 若 CI/他机无 antiword/soffice：用例按 `skipif` 跳过转换成功断言，但**兜底路径断言必须始终执行**（不依赖外部工具） |

**验收**：AC-V011-03（李海琦场景正文可打分、损坏 doc 兜底不中断、转 docx 后链接仍可提取）。

## Step 12 公共组件抽取降耦（无 FR，内部重构）✅ 已完成（2026-11-21，commit ca6434c；215 passed + tests 零触碰 + 六页实测）

纯重构，行为零变更。逐项清单（A 前端 / B 后端 / C 不做 / D 分级）见 [refactor-plan.md](refactor-plan.md)。

| 批次 | 内容 | 触及文件数 |
|---|---|---|
| 12-A（P0 前端） | `useBatchStatus` / `errText`+`ErrorCode` / `api/batches.ts` 端点层 + `exportBatchXlsx` | 新增 3 · 改 6 |
| 12-B（P0 后端） | `repo.py` 404 单源 / `constants.py` 状态与分数常量 | 新增 2 · 改 6 |
| 12-C（P1 前端） | `usePolling` / `PageState` / `BatchListPage` 重命名去重 | 新增 2 · 改 4 |
| 12-D（P1 后端） | `file_response.py` RFC5987 单源 / `materials_dict()` / `storage._data_root()` | 新增 1 · 改 3 |

**完成定义（四项全过才算完成）**：
1. `pytest` 178 基线全绿（新步骤新增的用例之外，原断言一条未改）；
2. `node node_modules/typescript/bin/tsc --noEmit` + `vite build` 通过；
3. 六页浏览器实测逐页通过（上下传/契约/进度/结果/统计/列表）；
4. PM 对照 `refactor-plan.md` 逐项核销，`-` 行数净变化与表内预估同向（允许小幅偏差）。

## Step 13 发布收口（v0.1.0 欠账）✅ 已完成（2026-11-23，commit 4ccea7e；服务器部署已验证后按用户要求拆除）

| 项 | 落点 |
|---|---|
| `.env.example` | `workspace/backend/.env.example`（键齐全、值留空/占位；**禁止填入真实 key**） |
| 根 `README.md` 部署手册 | 项目根：环境要求、MySQL 初始化、alembic 迁移、后端启动（`--workers 1` 硬约束）、前端构建与静态部署、`data/` 目录、零鉴权仅内网警告 |
| `alembic downgrade` 演练 | 实测 `downgrade -1` → `upgrade head` 往返，记录结果到 release-checklist |
| 前端 `dist` 静态部署验证 | `vite build` 产物起静态服务 + 指向真后端，六页冒烟 |
| release-checklist 逐项签收 | 本目录 [release-checklist.md](release-checklist.md) 全勾 |
| CHANGELOG「已知问题」节 | LLM 非确定性评分波动、串行批改耗时上限（76 份 ~20 分钟）、零鉴权仅内网 |
| memory 归档 | `memory/pipeline.md` 已完成卡迁 `memory/archive/`，`board.md` 覆盖重写 |

## Step 14 回归锚点更新（文档类）⬜ 待做——需先全量重批批次 26（真 LLM 约 20 分钟），再把实测值反填 testing-strategy §3

| 文件 | 改动 |
|---|---|
| [testing-strategy.md](testing-strategy.md) | 41 份原锚点 → 76 份新基线双栏表；原锚点标「历史记录」保留 |
| [release-checklist.md](release-checklist.md) | 回归项从「41 份」改为「76 份（批次 26）复现 解析76/URL69/封顶7/复核7」 |
| CHANGELOG | 记锚点口径变更（旧基准仅作历史对照，新验收以 76 份为准） |

---

## 依赖与顺序

```text
Step 9（内嵌图）─┐
Step 10（判定细分）├─→ Step 12（降耦，必须在 9/10/11 之后：避免重构与功能改动交织）
Step 11（.doc）  ─┘         │
                            ↓
                    Step 13（发布收口）→ Step 14（锚点更新）→ 打 tag v0.1.1
```

- Step 9/10/11 三者**互相有交叉**（Step 9 的重判依赖 Step 10 的 `is_capped`；Step 11 的 soffice 路复用 Step 9 的 media 提取），建议**一个 agent 一次做完 9+10+11**（同一批测试文件、同一批引擎文件），PM 一次验收。
- Step 12 降耦**必须单独一轮**：与功能改动混在一起时，测试失败无法区分是功能 bug 还是重构引入。
- 对应任务卡：判定精化三合一 = 一卡；降耦 = 一卡；发布收口 = PM 自做；锚点更新 = 随发布收口。

## 里程碑对照（ROADMAP v0.1.1 六项）

Step 9 = 内嵌图 → Step 10 = 判定细分 → Step 11 = .doc → Step 12 = 降耦 → Step 13 = 发布收口 → Step 14 = 锚点更新。
