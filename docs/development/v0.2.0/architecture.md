# v0.2.0 开发架构（delta）

> 只写相对 v0.1.1 的增量。基座架构见 [../v0.1.0/architecture.md](../v0.1.0/architecture.md) 与 [../v0.1.1/architecture.md](../v0.1.1/architecture.md)。接口事实依据 = [yuketang-api-recon.md](yuketang-api-recon.md)（探查实测）；产品契约 = [../../product/v0.2.0/delta-v0.2.0.md](../../product/v0.2.0/delta-v0.2.0.md)。

## 1. 新增集成层 `app/integrations/yuketang/`

雨课堂相关代码全部隔离在新包内（业务层不直接拼 URL、不直接摸 cookie）：

```text
app/integrations/yuketang/
├── auth.py        # 扫码中转：起临时 Playwright context → 官方登录页 → 二维码转发 →
│                  # 登录成功抓 context.cookies() 全量（含 httpOnly）→ Fernet 加密存库 → 销毁浏览器
├── client.py      # 会话客户端：解密 cookie → httpx 同域请求（串行小间隔）；
│                  # 统一失效检测（401/跳登录 → AppError("yuketang_session_expired")）
├── api.py         # 六个端点封装（courses_list / teach_log / subj_problem_list /
│                  # subj_user_list / correction / page_students），响应转 pydantic 模型
└── importer.py    # 导入管线（后台线程）：逐生下载附件 → 三材料落 uploads/{batch}/ →
                   # 复用 parse_and_persist 建批次 → 进度写 BatchStat（复用批改进度模式）
```

- **HTTP 客户端用 httpx（同步）而非再起浏览器**：探查已证实全部业务接口为同域 GET + Cookie；浏览器只在「扫码那一刻」需要（Playwright），拿到 cookie 后纯 HTTP。
- **克制策略**：请求间固定小间隔（如 300ms）、串行下载、无重试风暴（失败一次不自动重试，交导入界面手动重试）——对雨课堂的最小足迹。
- **D 方案验证位**：auth.py 实现前先用 Playwright 独立 context 探登录页二维码生成+轮询接口（`help` 探查记录进本文件补记）；无签名则 auth 走纯 HTTP（界面行为不变）。

## 2. 数据模型（新迁移一张表 + 一列）

```text
yuketang_sessions（新表，单行语义=当前连接）
  id / user_label（老师标识，一期单人）/
  cookie_encrypted Text（Fernet 密文，key=settings.ykt_cookie_key）/
  wx_user_id Int（雨课堂 user_id）/ connected_at / last_ok_at
batches.source（新列 String，default "manual"，取值 manual|yuketang）
batches.yuketang_exam_id（新列 Int 可空；唯一性约束 (classroom_id, exam_id) 语义放应用层判断——
  classroom_id 存 yuketang_classrooms 关联或冗余列；防重复导入提示 FR-V020-05）
```

- alembic 迁移照例**先临时库 upgrade→downgrade→upgrade 演练**再落生产库（P-026 惯例）。
- cookie 明文不出库：日志脱敏（client.py 统一 filter）、API 响应零回传、异常栈不带 header。

## 3. 前端改造：封面分流页 + 雨课堂链路三段（样式对齐雨课堂）

```text
新增 pages/Home（封面分流页，新默认首页）：
  两张入口卡片「雨课堂导入」/「手动上传」；手动上传 → 既有 UploadPage（行为不变）；
  历史批次列表（BatchListPage）导航常驻可达

新增 pages/YuketangPage（雨课堂链路单页三段或分页——拆卡时定）：
  连接段：「连接雨课堂」→ 展示中转二维码（后端轮询 /api/yuketang/session）→ 已连接态
  班级段：courses_list 树 → 选班级    ┐
  考试段：teach_log 过滤 type=5 →      ├─ 视觉样式模仿雨课堂教师端
          列表 → 详情（只读）→「批改」 ┘  （课程卡片+班级列表 familiar 形态，
                                        色彩/卡片语言向雨课堂靠，不像素级复刻）
导入：POST /api/yuketang/import {classroom_id, exam_id} → 后台管线 → 进度页（复用 ProgressPage 模式）→ 完成跳契约页
批次列表：来源 Tag（雨课堂/手动）
```

- API 层走既有 `src/api/` 端点层模式（端点函数化，页面禁拼 URL）。
- 路由调整：`/` 从批次列表改指封面分流页（原批次列表挪 `/batches` 或保留原路由+封面为 `/home`——拆卡时定，老书签不 404）。

## 4. 导入管线与既有批次管线的衔接（关键决策）

- **生成 zip 走既有 parse 路径，不旁路**：importer 把逐生附件按 `学号-姓名@提交时间#原名.docx` 命名写临时目录 → 打 zip → 与 roster xlsx（由 page-students 生成）、assignment（考题 HTML 存为 docx/html）一起落 `uploads/{batch}/` → 调用既有 `parse_and_persist`。**批改/结果/统计/预览全部零改动**——这是 v0.1.x 六页与引擎全复用的前提。
- 名单标记：roster xlsx 含全班 80 人；缺交 7 人自然由既有对账逻辑标出（探查证实subj_user_list 与 page-students 的并差即缺交）。
- 进度：复用 `BatchStat.progress` 模式（importer 阶段 progress.phase="importing"，完成后转 pending 交人工确认批改）。

## 5. 安全与合规边界（沿用并强化）

- 对雨课堂**只读**：除扫码登录外零写请求（AC-V020-03 抓包项）。
- 凭证：Fernet 加密（key 走 settings/env，不入仓库）；日志统一脱敏 filter。
- 上线前提（v0.2.0 发布收口时）：零鉴权 + CORS `*` 仅内网的约束对「持有老师雨课堂凭证」的系统**升级为硬约束**——上公网前必须引入最小鉴权（属发布收口决策，拆卡时定）。

## 6. 已知限制（进 CHANGELOG 已知问题）

- 多题试卷（课堂习题 10 题）导入 = 多 problem_id 循环，一期支持；**开放型作业**不支持（作业 tab 为空，接口形态不同）。
- 雨课堂 cookie 有效期未实测——实现期扫码后记录，超期提示重扫。
- 成绩回填雨课堂不做（写接口风控）。
