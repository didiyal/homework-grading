# v0.1.1 测试策略（testing-strategy）

> 承接 [../v0.1.0/testing-strategy.md](../v0.1.0/testing-strategy.md) 的四层金字塔（L1 组件确定性 / L2 组件 LLM 格式 / L3 轨迹 / L4 终态质量）。本文件只写 v0.1.1 的增量与基线变更。测试坑对齐 [memory/pitfalls.md](../../../memory/pitfalls.md)。

## 1. L1 新增用例点（三件判定精化）

### 1.1 内嵌图提取（FR-V011-01 / AC-V011-01）

| 用例 | 断言 |
|---|---|
| docx 含 `word/media/image1.png` | `build_record` 返回的 `rec.file` 含该图片 basename；`_extracted/` 下存在该文件 |
| 同 docx 含 3 张 media | 三张全部落盘，命名不冲突（带序号） |
| docx 无 media | 无多余文件产出（防误提取回归） |
| 两份 docx（不同 basename）各有 media | 落盘名带 docx basename 前缀，不互相覆盖 |
| 损坏 media 条目 | 跳过、不抛异常、`parse_note` 不被改写 |
| 单图 >20MB | 跳过并留 `parse_note` 提示（护栏） |
| planner 层：stub `understand_images` 返回含 gitee URL 的描述，正文无 URL | 轨迹出现两次 `doc_status`（原判 + `rejudge`）；最终 `doc_status` = 「报告+仓库(未核验)」；`urls` 含该链接 |

### 1.2 判定细分与封顶解耦（FR-V011-02 / AC-V011-02）

| 用例 | 断言 |
|---|---|
| 编程类·不联网，正文中文 ≥800 字，无 URL/主页 | `doc_status` = 「有报告·无仓库地址」；`is_normal` False；**`is_capped` False** |
| 编程类·不联网，正文中文 <800 字，无 URL/主页 | `doc_status` = 「有报告·无仓库」；`is_normal` False；**`is_capped` True** |
| 边界：正文恰 800 字 | 归 ≥800 档（「中等」下界含等号，与 `length_tier` 一致） |
| 编程类·不联网，有 repo URL | 「报告+仓库(未核验)」；`is_normal` True；`is_capped` False（v0.1.0 行为不变） |
| 编程类·不联网，无 repo 有 homepage | 「有报告·仅主页」；`is_capped` True（不变） |
| **报告类**（mode=报告类）同素材 | 无任何仓库类标注（「有报告」/「有报告(+仓库)」），`is_capped` False（品类互不干扰，同 FR-V010-15） |
| 通用集五档（仅图片/内容极少/内容不相关/格式未解析/仅仓库URL） | `is_capped` 全部 True（v0.1.0 封顶行为零变更） |
| `score_one(capped=True)` | score 强制 = base_score，`base_only=True`（与 LLM 输出无关） |
| `score_one(capped=False)` 且 status 非 normal | **score 取 LLM 输出**（不覆盖），`base_only` 取 LLM 值——本版新增语义 |

> 回归保护：既有 `test_doc_status.py` / `test_llm.py` 中所有「非 normal ⇒ 封顶」用例必须仍绿——它们走的是 `capped=True` 路径，语义未变。若某条失败，说明解耦把既有封顶行为改掉了。

### 1.3 `.doc` 格式（FR-V011-03 / AC-V011-03）

| 用例 | 断言 | 环境依赖 |
|---|---|---|
| 合法 `.doc`（antiword 可用） | 正文非空；`parse_note` 不含「格式未解析」；`fmt_tag` 标 `格式:doc` | `skipif` 无 antiword |
| 合法 `.doc`（antiword 不可用、soffice 可用） | 同上（走 soffice 转 docx 路） | `skipif` 两者皆无 |
| 转 docx 后含仓库链接 | `urls` 提取到该链接 | 同上 |
| 损坏 `.doc` | `parse_note` = 兜底文案；不抛异常；通用集判「格式未解析」；`is_capped` True | **无依赖，必须始终执行** |
| 两者都不可用（monkeypatch `shutil.which` 返回 None） | 同上兜底 | 无依赖（monkeypatch） |

## 2. L2 / L3（沿用，不重写）

- L2（LLM 输出格式）：`keyword_extract` / `contract_merge` / `image_understand` / `scoring` 的结构断言不变；新增一条 `score_one` 的 `capped` 参数路径覆盖（见 1.2 末两行，用 respx 录制回放）。
- L3（轨迹）：Step 9 的重判会新增一个 `doc_status` 轨迹步——既有 `test_planner.py` 的轨迹断言若按「doc_status 出现一次」计数，需**新增**一条针对含图且回灌的用例（既有用例不涉及回灌，不受影响；若受影响必须先确认是不是重构前的行为差异）。

## 3. L4 终态质量锚点（76 份为新基线）

**v0.1.0 原锚点保留为历史记录**（它对应 HydraulicTeach 实验一那份 41 份批次，是可追溯的旧基准）：

| 锚点 | v0.1.0 基准（41 份 · HydraulicTeach 实验一 · 2026-10-20） | **v0.1.1 基线（76 份 · 软件工程3班实验一 · 批次 26）** |
|---|---|---|
| 解析成功份数 | 41 | **76** |
| 有 URL 份数 | 33 | **69** |
| 仅基础分封顶份数 | 8 | **7** |
| 复核清单行数 | 8 | **7** |

**新基线的构成说明**：

- 76 份 = 批次 26 全量（软件工程3班雨课堂实验一，`projectTest/resource/软件工程3班雨课堂作业/雨课堂作业/实验一`）；
- 69 有 URL 是**修完 docx 超链接双路提取后**的数字（修复前 67，周子皓的 instrText 字段目标 URL 丢失即此处，CHANGELOG v0.1.0 已记）；
- 7 位异常学生 = 覃祯獒（有报告·无仓库，746 字）/ 李旺旺（仅主页 gitee.com/wz6577）/ 李海琦（.doc 未解析）/ 黄彦哲（无仓库，1583 字）/ 王星月（仅主页）/ 田小（无仓库，1000 字）/ 马林峰（无仓库但 10 张内嵌图）；
- **v0.1.1 三项精化实施后，7 位会变少**：马林峰（图里地址被识别 → 正常）、李海琦（.doc 可解析 → 正常）、覃祯獒/黄彦哲/田小（≥800 字无地址 → 「有报告·无仓库地址」，**仍进复核但不封顶**）。因此 v0.1.1 的验收口径是：
  - **封顶份数**应下降（马林峰、李海琦、覃/黄/田 5 人不再封顶 → 预计封顶 2 人左右：李旺旺、王星月「仅主页」仍封顶）；
  - **复核清单行数**预计仍为 7 或略降（覃/黄/田 进复核但不封顶，故「复核行」口径不含他们，需在实施后实测确定）；
  - 实施后**实测反填**本表，形成 v0.1.1 的真实基线数值，并记 CHANGELOG。

> 纪律：锚点对照是「数量级复现」而非逐分对齐（LLM 非确定）。实施后若某项与预期偏差大，先查判定逻辑与解析链路，确认无误后按实测值更新表格并写明原因。

## 4. 降耦重构的验收口径（Step 12）

| 判据 | 要求 |
|---|---|
| 既有断言 | **一条不得修改**（`git diff` 只允许测试文件新增行；出现任何删除/放宽即视为行为变更 → 回退实现） |
| 全量基线 | 178 passed 仍在其中且不降级 |
| 类型检查 | `tsc --noEmit` 通过 |
| 构建 | `vite build` 通过 |
| 交互 | 六页浏览器实测逐页通过（不靠单测覆盖交互） |
| 静态核查 | `grep` 三项目标归零（见 [refactor-plan.md](refactor-plan.md) 验收清单） |

## 5. 环境纪律（沿用 v0.1.0 §5）

- 解释器锁定 `requirements.txt` 对应 venv（坑 #21）；
- LLM key 走环境变量；测试默认录制回放不打真端点，真端点冒烟仅在验收轮；
- 子进程字节安全（`.doc` 转换与 soffice 调用必须在 GBK 环境跑一遍）；
- **单测不得依赖本机外部工具**：antiword / soffice 缺失时用 `skipif` 跳过成功路径，兜底路径必须始终可跑。
