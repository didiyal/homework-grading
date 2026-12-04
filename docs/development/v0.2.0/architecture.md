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

## 6. 缓存层（P-042~044 补记，2026-11-30）

用户反馈「试卷/详情/列表每次进入都要重新加载」，引入双层缓存，统一 SWR 模式（先显示缓存、后台静默刷新、force 强刷、损坏降级）：

**后端进程内 TTL 缓存**（模块级 dict + threading.Lock，单 worker 语义——与 `uvicorn --workers 1` 硬约束一致，多 worker 退化为偶发重取不出错）：

| 端点 | TTL | 实测冷/热耗时 | 备注 |
|---|---|---|---|
| `GET /exams/{id}/paper` | 无（轻端点本身只调 subj_problem_list） | 0.77s | 替代原 5.97s 重聚合 |
| `GET /classes/{id}/exams/gradable` | 10 分钟 | 7s / 0.009s | 批量判定，单场失败降级不炸整体 |
| `GET /exams/{id}` detail 聚合 | 60 秒 | 6.35s / 0.008s | 统计数据会随交卷变化故短 TTL |

均支持 `force=1` 跳过缓存；缓存内容为 model_dump 后的普通 dict（不缓存 model 实例）；测试有 autouse fixture 每测复位防串测。

**前端 sessionStorage SWR**（key 按 `ykt:<域>:v1:<定位键>` 命名）：
- 读取优先级 = 路由 state → sessionStorage → 网络；命中缓存首帧零骨架直接渲染；
- 挂载后无论是否命中都后台发一次普通请求，响应整体替换并写回，失败时保留缓存 + message 轻提示（不弹全屏错误）；
- 手动「刷新」按钮带 force 跳缓存；JSON 损坏/隐私模式 getItem/setItem 抛错全部 try/catch 降级纯网络；
- 防竞态用序号 ref（换考试/卸载时旧响应作废）。
- 不设前端 TTL（会话级，关标签页自动清），新鲜度闸门由后端 TTL 承担。

## 7. 已知限制（进 CHANGELOG 已知问题）

- 多题试卷（课堂习题 10 题）导入 = 多 problem_id 循环，一期支持；**开放型作业**不支持（作业 tab 为空，接口形态不同）。
- 雨课堂 cookie 有效期未实测——实现期扫码后记录，超期提示重扫。
- 成绩回填雨课堂不做（写接口风控）。
- **多图 vision 超时（批次 34 实测）**：Ark plan/v3 端点对单生 8 张以上内嵌图的 image_understand 调用 70~96s 后 `llm_bad_output`，4 名学生评分失败；单图/少图正常。修复方向：分批读图 + 单图失败降级，失败学生针对性重跑（D-34 记录）。

## 8. 补记：D 方案验证探查（D-29 落实，2026-11-24）

> 探查方式：Playwright **独立匿名 context**（全新无痕，不读任何用户 profile/存储）打开官方登录页，
> `page.evaluate(performance.getEntriesByType('resource'))` + request/response/websocket 事件监听，
> 四轮观察（25s/40s/40s/40s）。**只读纪律**：不扫码、不登录、不构造任何登录 POST 请求体；
> 输出仅记录键形与 URL 形状，不记录响应值（探查脚本在系统临时目录，已清理）。

### 登录链路实测（无头匿名环境）

| 环节 | 接口 | 签名参数 |
|---|---|---|
| 二维码生成 | `GET /api/v3/user/login/app-web-pre-info`（零 query 参数）→ `{code, msg, data:{qrContent(str·134), qrImage(str), token(str·187)}}` | **无**（query 全空，无 sign/ts/nonce 类键） |
| 扫码状态轮询 | `POST /api/v3/user/login/app-web-login`（零 query 参数；body 未采样——只读纪律不构造登录请求） | **无**（URL 无签名键；body 内容未知） |
| 登录页自刷新 | pre-info 每 ~30s 重复调用一次（二维码自动换码） | 无 |
| 轮询形态 | 响应在 40s 观察窗内不返回 ⇒ **长轮询**；未捕获 WebSocket | — |

- 二维码元素：`div#qrcode-box` 内 `img.logma`（`data:image/png;base64` 直出）——auth.py 现有候选
  选择器 `[id*='qr'] img` 可命中，无需改。
- **无头探查环境观察到风控迹象**：登录页出现腾讯拖拽验证码 iframe（`turing.captcha.gtimg.com`/
  `tcaptcha_iframe_dy`，可见态）与 hcaptcha 资源。

### 结论（D-29 判定项：有无签名参数 → 形态选择）

1. **登录链路无签名参数**——纯 HTTP 通道理论可行（GET pre-info 拿二维码+token → POST app-web-login
   轮询）。
2. **仍维持 C 形态（浏览器中转）**，理由有二：① POST body 与登录成功响应结构未采样（只读纪律），
   纯 HTTP 需再逆向一轮且随后端改版变脆；② 无头环境实测出现拖拽验证码风控——纯 HTTP 形态
   无人值守时会被验证码墙挡死，而浏览器中转由官方页自理验证码与轮询（login.js 自带 30s 换码），
   零逆向、改版不易碎（与 D-2026-11-24-29 的取舍一致）。
3. 界面行为不变（老师在本系统界面看二维码 → 扫码），两形态均可过 AC-V020-02；纯 HTTP 留档为
   D 备选，日后需要轻量化部署时再验证 POST body 契约与验证码绕行。
4. auth.py 实现不变（浏览器中转）；登录成功判定双保险（URL 离开登录页 ∨ 登录态 Cookie 特征名）
   维持。

### 真数据实测修正（2026-11-25）

用户真扫码后业务接口全部 `yuketang_session_expired`——PM 在雨课堂登录态浏览器做**隔离 fetch 实测**
（只读），修正鉴权契约：业务接口 = **Authorization JWT + Cookie 双要素**，缺一即 401：

| 实测组合 | 结果 |
|---|---|
| 仅 cookie（无 Authorization 头） | `401 errcode 401002` |
| 仅 `Authorization` 头（credentials omit） | `401 errcode 401002` |
| `Authorization` 头 + cookie | `200 errcode 0` 返回真实数据 |

- token 形态：**裸 JWT**（`eyJ0eXAiOiJK...`，283 字符，**无 Bearer 前缀**），存于登录页
  `localStorage['Authorization']`；同源另有 `localStorage['UserID']`（雨课堂 user_id）、
  `localStorage['Auth']`（36 字符）、`localStorage['x-client']='web'`。
- **auth.py 抓取改 bundle**：登录成功后在登录成功页面上 `page.evaluate` 只读抓取上述
  localStorage 键（取不到的键留空），与 `context.cookies()` 全量组成**凭证 bundle**
  `{"v": 1, "cookies": [...], "auth_header": "<裸 JWT 原样>", "user_id": ..., "auth_key": ..., "x_client": "..."}`
  整体 Fernet 加密进既有 `cookie_encrypted` 列（**列名与迁移不动**，只改内容形状；
  wx_user_id 从 bundle.user_id 回填）。
- **client.py 双带**：解密 bundle → httpx 请求头 `Authorization: <裸 JWT 原样，无 Bearer>` +
  Cookie 注入双带；bundle 旧形状（无 auth_header）→ 视为失效走 `yuketang_session_expired`
  （向后兼容：老会话直接提示重扫）。last_ok_at 逻辑不动。
- 回归锚：respx 拦截断言请求头 `Authorization == <假 JWT>` **且** cookies 在（双要素缺一不可）；
  旧形状 bundle → 过期码用例。
