# v0.2.0 任务分解（task-breakdown）

> 每 Step 标注 FR/AC（见 [../../product/v0.2.0/delta-v0.2.0.md](../../product/v0.2.0/delta-v0.2.0.md)）。先写失败测试再实现（L1 纪律）适用于 Step 1~4 的核心函数。指派与验收纪律同 v0.1.1（pipeline 建卡 → agent 实施 → PM 独立验收）。

## Step 1 扫码连接（FR-V020-02 / AC-V020-02）

- 先探后写：Playwright 独立 context 探登录页二维码链路（D-2026-11-24-29 的 D 方案验证）→ 结论决定 auth.py 走浏览器中转还是纯 HTTP
- `app/integrations/yuketang/auth.py`（扫码中转 + 抓全量 cookie + Fernet 加密存库 + 断开清凭证）
- `yuketang_sessions` 表迁移（临时库往返演练）
- 端点：`GET /api/yuketang/session`（状态）/ `POST /api/yuketang/connect`（发起扫码）/ `DELETE /api/yuketang/session`（断开）
- 前端连接段（二维码展示 + 已连接态 + 重扫提示）
- 顺手实测 cookie 有效期（记录到本文件补记）

## Step 2 雨课堂 API 封装（FR-V020-03/04/05/06 的数据层）

- `client.py`（httpx + cookie + 统一失效检测 + 串行间隔）+ `api.py` 六端点封装（响应转 pydantic）
- 用探查实测样例做 **脱敏 fixtures**（tests/fixtures/yuketang/*.json），L1 全 mock 不打真接口
- 失效检测用例：cookie 失效 → AppError("yuketang_session_expired")

## Step 3 前端封面分流页 + 班级/考试/详情（FR-V020-01/03/04/05 / AC-V020-01/03/04）

- **封面分流页**（新默认首页）：「雨课堂导入」/「手动上传」双卡片，手动上传直通既有上传页，批次列表导航常驻
- YuketangPage 三段式（连接段 Step 1 已出）+ **样式对齐雨课堂教师端**（课程卡片/班级列表 familiar 形态）
- 批次列表来源 Tag（FR-V020-07）
- 考试详情严格只读（前端无写入口 + 后端端点全部 GET）

## Step 4 导入管线（FR-V020-05 / AC-V020-04，本版重心）

- `importer.py` 后台线程：逐生下载（命名对齐约定）→ 三材料落 uploads → 复用 `parse_and_persist`
- 进度（复用 BatchStat 模式）+ 可重试 + 重复导入提示（同 classroom+exam）
- 端点：`POST /api/yuketang/import` + `GET /api/yuketang/import/{batch_id}/progress`
- roster xlsx 由 page-students 生成（学号/姓名/行政班），assignment 由考题 HTML 生成
- **既有六页/引擎零改动是硬验收项**（diff 检查）

## Step 5 回归与真数据锚点

- 全量 pytest（262 基线 + 新增）+ tsc/build
- **真数据 E2E**：连接 → 选软件工程 04 班 → 实验一 → 导入（73 份）→ 契约 → 批改 → 结果——与批次 28（同一考试的本地数据）对照解析数/名单数/缺交数（80/73/7）
- 抓包确认导入前雨课堂全 GET（AC-V020-03）

## Step 6 发布收口

- CHANGELOG / 架构补记 / release-checklist / 上云部署评估（Chromium 镜像 + 最小鉴权决策——涉及公网暴露的决策需用户拍板）
- 打 tag `v0.2.0`

## 依赖与风险

- Step 1 的 D 方案探查结论影响 auth 形态（界面行为不变，两形态都过 AC-V020-02）
- 雨课堂接口改版风险：fixtures + pydantic 校验先崩在测试层；六端点均已实测（探查报告）
- 风控未知数：73 连发下载是否触发限流未知——Step 4 串行小间隔先行，真数据 E2E 实测
