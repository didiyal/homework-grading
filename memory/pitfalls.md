# pitfalls — 坑点记录（append-only）

> 每条：日期 / 来源 / 坑 / 影响面。确认失效移入文末「已失效」节（不删除）。

## 活跃坑点

- **2026-11-12 / skill BOUNDARY-ISSUES #20（41 份批次实测事故）/ 仓库核查模式必须显式传递**：联网核查参数误传（require_repo=True 而非『不联网』）导致全员误判「仓库不可达」封顶基础分。影响：批改引擎的核查模式参数设计必须显式枚举（联网/不联网/报告类），不用布尔隐含；测试需覆盖此误用。
- **2026-11-12 / skill BOUNDARY-ISSUES #21 / 多 Python 共存依赖漂移**：本机多解释器依赖不一致，prereq 检查输出 `USE_PYTHON=<路径>` 后必须全程使用该解释器。影响：产品部署用 venv/requirements 锁定，杜绝系统级多解释器歧义。
- **2026-11-12 / skill 脚本实践 / 中文 Windows 子进程字节安全**：subprocess 捕获 bytes 后需 utf-8/replace 解码，默认 GBK 会崩。影响：后端所有子进程调用（git、解析器）统一字节安全封装。
- **2026-11-12 / homework-statistics 代码阅读 / 参考时不继承三坑**：①明文凭据硬编码+Cookie 打印（安全）②fastjson 1.2.6 历史漏洞（依赖）③总批改表表头与数据列错位、空目录 NPE（质量）。影响：接口链路参考重写时此三类问题列入 code review 检查项。
- **2026-11-12 / homework-statistics 代码阅读 / 文件名异常中断统计**：文件名不含 `-` 时 substring 抛异常中断全班统计；同生多文件相互覆盖。影响：新解析器对异常文件名跳过+记 parse_note，不中断；同生多份取正文最长并留痕（skill 已验证此策略）。

## 已失效

（暂无）
- **2026-11-12 / 用户评审 v0.1.0 FR / zip 内文件名不严格遵循「学号-姓名@时间戳#原名」**：实例（如 202210120520-闵宇凡-软件工程实验三.zip）证明学生常缺 @、改文件名；解析必须尽力模式+名单外兜底+可配置正则（skill 默认正则已兼容）。影响：FR-02 已按此修订（D-16），后续解析器实现不得假设文件名严格规范。
- **2026-11-12 / paper-search-pro skill 首跑验证 / 中文 Windows GBK 输出坑再现**：agent_search 的 json.dump 到 stdout 被 GBK 重定向截断（UnicodeEncodeError），且 PYTHONIOENCODING=utf-8 对此无效——必须 `python -X utf8`；另外 OpenAlex 匿名共享池 429 限流会随机打断（curl 直连 200 但 pyalex 连发即 429），稳定使用需在 `~/.paper-search-pro/config.yaml` 配 openalex_email 或 api_key（免费申请）；NSSD 中文源对无浏览器 UA 的请求返回 403。影响：后续跑该 skill 的标准姿势 = `python -X utf8` + crossref 兜底路径 + 配 openalex email。
- **2026-11-12 增补 / paper-search-pro / OpenAlex key 已配置但直测 helper 仍 429 的原因**：`search_works` 等 helper 不自动加载 config——必须先调 `openalex_helper.init_pyalex(load_config())` 把 key 挂到 pyalex 全局（agent_search 主入口会做，直接 import helper 单测时容易漏）。标准直测姿势：`load_config() → init_pyalex(c) → helper`；全链路跑通用 `python -X utf8 -m scripts.agent_search`。
- **2026-11-12 / 角色纪律（用户定，最高优先级流程坑）/ 主会话不亲手写开发代码**：ZCode 主会话 = 项目经理+技术负责人（论文流程/需求文档/代码审查）；开发实现一律 pipeline 建卡 → 指派 agent → 对照 FR/AC 验收 → 状态回写。违反即返工。
