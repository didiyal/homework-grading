# 雨课堂接口探查报告（P-031，2026-11-24）

> v0.2.0 第一步产出。**只读探查**：全程 GET 请求与页面导航，未触发任何写操作（批量下载/导出/批改提交均未点击），未保存任何 cookie/token，样例 URL 只截前缀；下载样例 1 份至系统临时目录验证后即清理，不入仓库。
> 探查方式：ego-browser 登录态实测（长江雨课堂教师端）+ 参考实现 `homework-statistics/`（Java，2023 版）对照。

## 0. 平台与账号

- 站点：**长江雨课堂** `https://changjiang.yuketang.cn`（三峡大学 `university_id=2701`；文件存储域 `yangtse-oplat.xuetangx.com`）
- 登录：微信 / 雨课堂 APP 扫码；会话 = 同域 Cookie（教师端 SPA `/v2/web/index`）
- 参考项目（homework-statistics，Selenium 抓 Cookie + HttpClient 调接口）的三个核心接口在当前版本**全部仍有效**，本次实测逐一确认

## 1. 接口链路（班级 → 考试 → 提交 → 附件，五步）

### ① 课程班级列表
`GET /v2/api/web/courses/list?identity=1`

```json
data.list[]: { "id": 2055464, "name": "软件工程",
  "classrooms": [ { "id": 25560475, "name": "2026秋-(04)205T0179",
                    "term": 202601, "students_count": 80, "course_id": 2055464 } ] }
```

实测：软件工程课程下 2026 秋 04 班（80 人）/ 03 班（81 人）、2025 秋 01 班（91 人）；另有软件测试课程多班。

### ② 考试/作业清单（两个互补来源）
- `GET /v2/api/web/logs/teach/{classroom_id}?actype=-1&prev_id=-1&offset=1&sort=-1`
  → `data.activities[]`：`{ type: 5, id, courseware_id, title, finished, unfinished, total_score, problem_count, is_single_paper, deadline, limit }`
  **type=5 = 试卷（考试/习题）；type=14 = 课件**。actype=100（试卷过滤值）实测返回空，用 -1 全量后按 type 过滤。
- `GET /v/course_meta/get_export_activities/{classroom_id}` → `{ activities: [{ id, courseware_id, title, type, create_time, is_single_paper }] }`（导出向清单，字段较少）
- 页面路由模式：**`/v2/web/papersummary/{courseware_id}/{classroom_id}`**——且 **exam_id == courseware_id**（下述考试类接口全部用它）

实测：软件工程实验一 = `exam_id 2141197`（2026-09-24 发布，73 人完成 / 7 未开始 / 80 人；同班另有实验二/三/四、综合测验1、课堂习题一~五、团队项目-立项说明书等 type=5 活动）

### ③ 主观题列表
`GET /v/exam/stats/subj_problem_list?classroom_id={}&exam_id={}`

```json
data.problem_list[]: { "index": 1, "ai_corrected_count": 0, "ai_can_correct_count": 73,
  "content": { "ProblemID": 100964954, "Type": "ShortAnswer", "Body": "<div…考题 HTML…" } }
```

考题正文（HTML）就在 `Body` 里——**可直接作为系统的「作业要求」材料**。多题试卷（如课堂习题五 10 题）会有多个 problem_id。

### ④ 提交学生名单
`GET /v/exam/stats/subj_user_list?classroom_id={}&exam_id={}&problem_id={}&page=1&page_size=10000&status=0&search_value=&order_key=&reverse=0`

```json
data.user_exercise_list[]: { "user_id": 33027104, "name": "陈亚平", "number": "202110120731",
  "submit_time": "2026-10-09 23:57:48", "score": -1, "rid": 91350181,
  "status": 0, "anomaly_status": 0, "count_words": 0, "count_picture": 0 }
```

实测 73 人（score=-1 = 未批改）。`number` = 学号、`submit_time` 与本项目 zip 命名约定的「学号-姓名@时间」可直接对齐。缺交 = 全班成员名单减此列表（名单来源待探：成绩单/成员管理页接口）。

### ④' 全班名单（缺交基准，补探 2026-11-24 用户授权「探一探」）
`GET /api/open/classroom/member/page-students?classroom_id={}&role=5&page_size=100&page=1&order_field=&search=`

```json
data: { "count": 80, "student_count": 80, "num_pages": 1,
  "results": [ { "user_id": 50379421, "name": "李奇麟", "school_number": "202410120507",
                 "tradition_class_name": "24计科5班", "department_name": "计算机与信息学院", … } ] }
```

- 全班 80 人一页拉完（page_size=100）；**学号/姓名/行政班齐备**
- **缺交 = 全班（page-students）− 已提交（subj_user_list），无需花名册 xlsx**——雨课堂导入路径下 roster 材料由系统自动生成

### ⑤ 单生批改详情 + 附件下载
`GET /v/exam/correction?classroom_id={}&exam_id={}&user_id={}&problem_id={}`

```json
data.subj_result: { "content": …, "attachments": { "filelist": [ {
  "fileType": "docx", "fileName": "202110120731-陈亚平-软件工程实验一.docx",
  "fileSize": "0.36MB", "_fileSize": …, "fileUrl": "https://yangtse-oplat.xuetangx.com/exam_attachments/2701/2026-10-09/2141197/33027104/1009…",
  "fileID": … } ] } }
```

- **fileName 已是「学号-姓名-作业名」形态**（与本项目约定天然一致，只差 `@时间#原名` 段可从 subj_user_list 拼）
- `answer` 为空（纯文件提交）
- **fileUrl 直接 GET 可下载**（浏览器会话内验证通过；是否依赖 Cookie/预签名待实现阶段抓包确认）
- **端到端实测**：下载 陈亚平样例 377,935B，`PK\x03\x04` docx 头有效 → 临时目录验证后清理

## 2. 数据形态结论（用户问「下载的数据是不是大压缩包」）

- **API 逐生取附件，天然按生拆分**：每生每题一个 filelist 条目，不需要适配「一个大压缩包」形态；命名已带学号-姓名。
- summary 页另有**「批量下载」「导出数据」按钮** → 走 `/edu_admin/download_center/list/` 异步导出任务中心。**本次未触发**（点击会在服务端建导出任务 = 写操作，违反只读纪律）；若实现阶段想要整包，再评估该任务链路。
- **下载策略定案（2026-11-24 用户确认）**：采用**脚本思路的自循环批量**——即 homework-statistics 的做法（其内部就是循 subj_user_list 逐生调 correction 下载）；「批量」是老师感知（点一下自动拉全班），「逐生」是程序实现，73 份预计一两分钟。不用雨课堂服务端打包任务（未验证、形态不可控、有写副作用）；若日后遇到限流再评估兜底。
- 与系统三材料的映射：
  | 系统材料 | 雨课堂来源 |
  |---|---|
  | 作业要求 assignment | `subj_problem_list` 的考题 HTML（`Body`）|
  | 花名册 roster | **`page-students` 全班名单自动生成**（缺交 = 全班 − 已提交）|
  | 学生提交 submissions | 逐生 `correction` → `filelist` → fileUrl 自循环下载后拼 zip（命名可完全对齐现有约定）|

## 2'. 页面动线定案（2026-11-24 用户两轮修订定版）

**第一轮**：选定考试后**不直接进导入**：先展示**考试详情页**（考试内容预览 + 基本提交情况，对齐雨课堂 papersummary 页所见：考试时间/完成与未完成人数/分数分布/题目统计），老师**点「批改」才进入导入与批改环境**（自动拉三材料 → 衔接现有契约配置页）。

**第二轮（终版，用户批注「封面分流 · 两个链路」）**：①系统入口改为**封面分流页**——两张入口卡片「雨课堂导入」/「手动上传」，点手动上传**直接进既有批次上传页**，历史批次列表导航常驻；②雨课堂链路 = 扫码连接 → 选班选考 → 考试详情（只读）→ 点「批改」→ 导入 → 契约页；③**班级/考试等雨课堂相关页面的视觉样式模仿雨课堂教师端**（老师零学习成本，不要求像素级复刻）；④批次列表标注来源，两链路批次统一管理。落档：product/v0.2.0/delta（FR-V020-01~07）。

## 3. 待实现阶段确认（本次未覆盖）

1. ~~Cookie 获取方式~~ → **已定案（D-2026-11-24-29，用户拍板接受 Chromium 代价）**：主路径 = **服务端 Playwright 扫码中转**（后端起无头浏览器开雨课堂登录页 → 二维码中转到我们界面 → 老师扫码 → `context.cookies()` 抓全量含 httpOnly → 加密存库 → 浏览器销毁；零逆向、官方页面自轮询、官方改版不易碎）。实现期用 Playwright 独立 context 定向探查登录页二维码生成+轮询接口链路——**无签名则切更轻的纯 HTTP 模式（D 备选），有签名维持 C**；扫码成功后顺手实测 cookie 实际有效期定「重扫周期」预期。配套：cookie Fernet 加密存库、失效检测 = 接口 401/跳登录 → 提示重扫（不做自动续期逆向）。部署代价：Docker 镜像装 Chromium（约 +300MB，v0.2.0 上云时处理；Windows 本地无压力）。iframe 嵌入/手动导出/官方开放平台三方案已排除（跨域拿不到 cookie / 老师体验灾难 / 个人申请不到）
2. **fileUrl 鉴权依赖**：跨域存储是否需要主站 Cookie 或为预签名 URL（本次只验证了浏览器内可下）
3. ~~**名单接口**~~：✅ 已补探（page-students，见 §4'）；仅剩「考试维度已批/未批状态合并展示」实现时细化
4. **课堂习题 vs 单卷实验**：多题试卷的批改循环（每 problem_id 一轮 subj_user_list/correction）
5. ~~下载中心异步导出~~：已定案不用（见 §2 下载策略）；仅留档

## 4. 探查轨迹（可回查）

- 页面路由：`/v2/web/index` → `teacherLog/{classroom_id}` → `papersummary/{courseware_id}/{classroom_id}` → `/subject?type=7&classroom=&exam_id=`（批改页，新标签）；成员管理 = `teacherLog/...?tab=manage`
- 名单补探（space #4，2026-11-24）：成员管理页捕获 `page-students` 并全量验证 80 人
- 任务空间：ego-browser space #1「雨课堂接口探查-只读」、#4「雨课堂名单接口探查-只读」（均已 finish）
