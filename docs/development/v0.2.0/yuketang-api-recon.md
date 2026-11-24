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
- 与系统三材料的映射：
  | 系统材料 | 雨课堂来源 |
  |---|---|
  | 作业要求 assignment | `subj_problem_list` 的考题 HTML（`Body`）|
  | 花名册 roster | 雨课堂名单接口（待探：成绩单/成员管理页）或沿用 xlsx 上传 |
  | 学生提交 submissions | 逐生 `correction` → `filelist` → fileUrl 下载后拼 zip（命名可完全对齐现有约定）|

## 3. 待实现阶段确认（本次未覆盖）

1. **Cookie 明细**：哪些 cookie、有效期、域隔离——实现时从登录态抓包（参考项目 Selenium 方案仍然可行；ego-browser 抓取也可评估）
2. **fileUrl 鉴权依赖**：跨域存储是否需要主站 Cookie 或为预签名 URL（本次只验证了浏览器内可下）
3. **名单接口**：成绩单/成员管理页的全班名单（含缺交学生）接口未探
4. **课堂习题 vs 单卷实验**：多题试卷的批改循环（每 problem_id 一轮 subj_user_list/correction）
5. **下载中心异步导出**：如需「整包」形态再探 `/edu_admin/download_center/` 任务创建（有写副作用，需单独授权）

## 4. 探查轨迹（可回查）

- 页面路由：`/v2/web/index` → `teacherLog/{classroom_id}` → `papersummary/{courseware_id}/{classroom_id}` → `/subject?type=7&classroom=&exam_id=`（批改页，新标签）
- 任务空间：ego-browser space #1「雨课堂接口探查-只读」（已 finish）
