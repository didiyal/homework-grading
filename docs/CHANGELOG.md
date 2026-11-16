# 更新日志

> 降序（最新在顶）。进行中版本标「（进行中，未发布）」。

## v0.1.0 - （进行中，未发布）

### 进行中

- 2026-11-12 **新增** development/v0.1.0 四份文档：架构设计（双模式编排+7 工具层+判定分层+人审点+ER/API）、任务拆解（Step 0~8 对 FR）、测试策略（AC×18 地图+41 份回归基准）、发布检查清单；决策 D-17 引擎定案（Pydantic AI，Pi=TS 不可用/LangGraph 备选）
- 2026-11-12 **变更** CONTRIBUTING：development 层加第 4 份 architecture.md（论文素材源）
- 2026-11-12 **新增** product/v0.1.0 三件套（产品概述 / 功能需求 FR-V010-01~23 / 验收标准 AC-V010-01~17），product/current.md 指向 v0.1.0
- 2026-11-12 **新增** 项目协作记忆区 memory\（board/pipeline/pitfalls/archive，铁律「沟通不落盘」）；决策 D-13 引擎架构定案、D-14 文档节奏、D-15 记忆区落档
- 2026-11-12 建立 docs 文档体系骨架（参照 ctgu-models 四层结构 + 毕设扩展 academic/ 与 decision-log.md）
- 2026-11-11~12 需求挖掘 5 轮问答完成，结论落档 decision-log.md（18 条决策）
- 2026-10-28 克隆 homework-statistics 参考仓库并完成代码阅读（雨课堂下载 + 统计工具集）
- 2026-11-15 **变更** testing-strategy.md 测试分层升级为四层测试金字塔（L1 组件确定性/L2 组件 LLM 格式/L3 轨迹过程/L4 终态质量锚点），依据业界 agent 测试共识（LangSmith/DeepEval/Anthropic）；LLM-as-judge 留 v0.3 评估
- 2026-11-16 **新增** backend Step 0~4 五卡实施完成（骨架十表 ORM/上传门闩/花名册对账/引擎工具层移植/LLM 四函数+契约路由），全量测试 106 passed；依赖冲突锁定（pydantic-ai-slim 1.0.18/openai 2.14.0/otel 1.43.0）；GLM 真 key 待 Step 5 验收轮
- 2026-11-16 **新增** backend Step 5（固定计划执行器+后台线程+中断恢复，23 用例 L3 轨迹）、Step 6+7（结果改分留痕/复核单源/三 Sheet Excel/统计，22 用例）；全量 152 passed
- 2026-11-16 **新增** Step8 端到端真批改冒烟 11 项全通（上传→门闩→契约→confirm→start→progress→results→stats→export.xlsx）
- 2026-11-16 **变更** 修补卡 D-19/D-19a：LLM 统一 max_tokens+180s 超时+禁思考开关（Ark coding 模型长思考链 306s→8.5s 实测）；E2E 首轮暴露
