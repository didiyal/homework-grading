"""雨课堂六端点封装（v0.2.0 Step 2）：响应 → pydantic 模型 + 分页全量拉取。

接口事实全部以探查报告 docs/development/v0.2.0/yuketang-api-recon.md 的
实测结构为准；fixtures 脱敏样例即按该结构构造（tests/fixtures/yuketang/）。

**真数据实测的类型漂移修正（2026-11-25）**：logs/teach 的 create_time/deadline
实际是毫秒时间戳（int），而 get_export_activities 的同名字段是字符串——
Activity 用 `_ms_or_str` 校验器两种都吃（int → 本地时间字符串），防真数据 500。
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator

from app.integrations.yuketang.client import YuketangClient

# 分页循环的保险上限（防雨课堂改版后 num_pages 异常导致的无限循环）
_MAX_PAGES = 200

# teach_log 的 offset 语义 = 「返回前 N 条」（累积式，实测 offset=50 一次拉全
# 20 条活动/11 张试卷且 has_more=False；2026-11-25 真数据探明——原来 offset=1
# 只返回 1 条导致「考试列表只有一张」）。取 200 兜住整学期日志，一次拉全。
_TEACH_LOG_OFFSET = 200

# 全量名单的单页大小（探查实测：80 人一页拉完）
PAGE_SIZE_USERS = 100


def _ms_or_str(v):
    """毫秒时间戳（int/float）→ 本地时间字符串；字符串原样透传。"""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return datetime.fromtimestamp(v / 1000).strftime("%Y-%m-%d %H:%M")
    return v


# ======================================================================
# pydantic 模型（extra=ignore：雨课堂加字段不炸，取实测用到的字段）
# ======================================================================

class _IgnoreExtra(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ClassroomBrief(_IgnoreExtra):
    id: int
    name: str
    term: int | None = None
    students_count: int | None = None
    course_id: int | None = None


class Course(_IgnoreExtra):
    id: int
    name: str
    classrooms: list[ClassroomBrief] = []


class Activity(_IgnoreExtra):
    """teach_log 活动：type=5 试卷（考试/习题），type=14 课件（调方过滤）。"""

    type: int
    id: int
    courseware_id: int | None = None
    title: str | None = None
    create_time: str | None = None
    finished: int | None = None
    unfinished: int | None = None
    total_score: float | None = None
    problem_count: int | None = None
    is_single_paper: bool | int | None = None
    deadline: str | None = None
    limit: int | None = None

    # 真数据实测（2026-11-25）：teach_log 的时间是毫秒时间戳 int；fixtures 造的是
    # 字符串（export_activities 形态）——校验器两种都吃，int 转本地时间字符串。
    _ms = field_validator("create_time", "deadline", mode="before")(_ms_or_str)


class ProblemContent(_IgnoreExtra):
    ProblemID: int
    Type: str | None = None
    Body: str | None = None  # 考题 HTML，可直接作为「作业要求」材料


class SubjectProblem(_IgnoreExtra):
    index: int
    ai_corrected_count: int | None = None
    ai_can_correct_count: int | None = None
    content: ProblemContent


class SubjectUser(_IgnoreExtra):
    """提交名单行：number=学号；score=-1 未批改。

    学院/行政班由 detail 聚合从同 user_id 的 stats_user 行回填；摘要形态没有
    stats_user 全班行可合并时保持 None，响应字段形状始终一致。
    """

    user_id: int
    name: str
    number: str | None = None
    department_name: str | None = None
    tradition_class_name: str | None = None
    submit_time: str | None = None
    score: float | None = None
    rid: int | None = None
    status: int | None = None
    anomaly_status: int | None = None
    count_words: int | None = None
    count_picture: int | None = None


class StatsUserRow(_IgnoreExtra):
    """stats_user 全班表现表行（P-040 真链路实测形态，实验一 exam_id=2141197）。

    /v/exam/stats/user 对该考试返回的不是摘要字段，而是全班完整表现表分页：
    {count: 80, num_pages: 8.0, user_list: [每页 10 行]}——行含 status/score 等
    （无 submit_time；score 未提交者为 0.0，不可信，以 subj_user_list 为准）。
    摘要字段（done_users_count 等）在客观题考试（习题六）形态下才存在。
    """

    user_id: int
    name: str | None = None
    number: str | None = None
    status: int | None = None
    index: int | None = None
    score: float | None = None
    monitor_status: int | None = None
    tradition_class_name: str | None = None
    department_name: str | None = None


class AttachmentFile(_IgnoreExtra):
    fileType: str | None = None
    fileName: str | None = None
    fileSize: str | None = None
    fileUrl: str | None = None
    fileID: int | None = None


class CorrectionDetail(_IgnoreExtra):
    """单生批改详情：attachments.filelist 拍平成附件列表。"""

    content: str | None = None
    attachments: list[AttachmentFile] = []


class StudentMember(_IgnoreExtra):
    """全班名单行（page-students）：school_number=学号，行政班齐备。"""

    user_id: int
    name: str
    school_number: str | None = None
    tradition_class_name: str | None = None
    department_name: str | None = None


# ======================================================================
# 六端点封装
# ======================================================================

def courses_list(client: YuketangClient) -> list[Course]:
    """课程班级树（identity=1 教师）。"""
    data = client.get_data("/v2/api/web/courses/list", identity=1)
    rows = data.get("list", []) if isinstance(data, dict) else []
    return [Course.model_validate(r) for r in rows]


def teach_log(client: YuketangClient, classroom_id: int, actype: int = -1) -> list[Activity]:
    """动态日志（actype=-1 全量；actype=100 实测返回空 → 调方按 type 过滤 type=5）。"""
    data = client.get_data(
        f"/v2/api/web/logs/teach/{classroom_id}",
        actype=actype, prev_id=-1, offset=_TEACH_LOG_OFFSET, sort=-1,
    )
    rows = data.get("activities", []) if isinstance(data, dict) else []
    return [Activity.model_validate(r) for r in rows]


def subj_problem_list(client: YuketangClient, classroom_id: int, exam_id: int) -> list[SubjectProblem]:
    """主观题列表（考题 HTML 在 content.Body）。"""
    data = client.get_data(
        "/v/exam/stats/subj_problem_list", classroom_id=classroom_id, exam_id=exam_id,
    )
    rows = data.get("problem_list", []) if isinstance(data, dict) else []
    return [SubjectProblem.model_validate(r) for r in rows]


def subj_user_list(
    client: YuketangClient, classroom_id: int, exam_id: int, problem_id: int,
    page_size: int = PAGE_SIZE_USERS,
) -> list[SubjectUser]:
    """提交学生名单（page 参数循环拉全量；status=0 全部状态）。"""
    results: list[SubjectUser] = []
    for page in range(1, _MAX_PAGES + 1):
        data = client.get_data(
            "/v/exam/stats/subj_user_list",
            classroom_id=classroom_id, exam_id=exam_id, problem_id=problem_id,
            page=page, page_size=page_size, status=0, search_value="", order_key="",
            reverse=0,
        )
        rows = data.get("user_exercise_list", []) if isinstance(data, dict) else []
        results.extend(SubjectUser.model_validate(r) for r in rows)
        if len(rows) < page_size:  # 末页（不足一页或空页）→ 收敛
            break
    return results


def correction(
    client: YuketangClient, classroom_id: int, exam_id: int,
    user_id: int, problem_id: int,
) -> CorrectionDetail:
    """单生批改详情：正文 + 附件 filelist（fileUrl 直接 GET 可下载，探查 §⑤）。"""
    data = client.get_data(
        "/v/exam/correction",
        classroom_id=classroom_id, exam_id=exam_id,
        user_id=user_id, problem_id=problem_id,
    )
    subj_result = data.get("subj_result") or {} if isinstance(data, dict) else {}
    detail = CorrectionDetail(
        content=subj_result.get("content"),
        attachments=[],
    )
    raw_attachments = subj_result.get("attachments") or {}
    files = raw_attachments.get("filelist") or [] if isinstance(raw_attachments, dict) else []
    detail.attachments = [AttachmentFile.model_validate(f) for f in files]
    return detail


def page_students(
    client: YuketangClient, classroom_id: int, role: int = 5,
    page_size: int = PAGE_SIZE_USERS,
) -> list[StudentMember]:
    """全班名单（缺交 = 全班 − 已提交；探查 §④'）。page 参数循环拉全量。"""
    results: list[StudentMember] = []
    num_pages: int | None = None
    for page in range(1, _MAX_PAGES + 1):
        data = client.get_data(
            "/api/open/classroom/member/page-students",
            classroom_id=classroom_id, role=role, page_size=page_size, page=page,
            order_field="", search="",
        )
        rows = data.get("results", []) if isinstance(data, dict) else []
        results.extend(StudentMember.model_validate(r) for r in rows)
        if isinstance(data, dict) and isinstance(data.get("num_pages"), int):
            num_pages = data["num_pages"]
        # 收敛条件：num_pages 权威（翻了最后一页即停）；无 num_pages 才用
        # 「不足一页」启发式（否则 2 行/100 页大小时会漏掉后续页）
        if num_pages is not None:
            if page >= num_pages:
                break
        elif len(rows) < page_size:
            break
    return results


# ======================================================================
# 详情聚合辅助（stats —— 探查报告未实测，宽松透传；真数据 E2E 对照修正）
# ======================================================================

def stats_basic(client: YuketangClient, classroom_id: int, exam_id: int) -> dict:
    """考试基本统计摘要（papersummary 页数据源之一）。结构未实测 → 原样透传。"""
    data = client.get_data(
        "/v/exam/stats/basic", classroom_id=classroom_id, exam_id=exam_id,
    )
    return data if isinstance(data, dict) else {}


def stats_user(client: YuketangClient, classroom_id: int, exam_id: int) -> dict:
    """按用户的统计摘要（分数分布/完成情况）。结构未实测 → 原样透传。"""
    data = client.get_data(
        "/v/exam/stats/user", classroom_id=classroom_id, exam_id=exam_id,
    )
    return data if isinstance(data, dict) else {}


def stats_user_full(
    client: YuketangClient, classroom_id: int, exam_id: int,
) -> tuple[list[StatsUserRow], dict]:
    """stats_user 全班名单拉全 + 原样摘要透传（P-040 真链路实测修正）。

    两种形态兼容：
    - **全班表现表分页形态**（实验一实测）：data 含 ``user_list`` 键 +
      ``count``/``num_pages`` → 按 num_pages 循环拉全（每页 10 行，page 参数；
      失败降级保留已拉到的名单），返回 (全班行, 原样 data)；
    - **摘要形态**（客观题考试习题六：done_users_count 等）：无 ``user_list``
      键 → 不再翻页，返回 ([], 原样 data)。
    """
    data = client.get_data(
        "/v/exam/stats/user", classroom_id=classroom_id, exam_id=exam_id,
    )
    if not isinstance(data, dict) or "user_list" not in data:
        return [], data if isinstance(data, dict) else {}
    rows = [StatsUserRow.model_validate(r) for r in data.get("user_list") or []]
    raw_pages = data.get("num_pages")
    try:
        num_pages = int(raw_pages) if raw_pages is not None else 1
    except (TypeError, ValueError):
        num_pages = 1
    for page in range(2, min(num_pages, _MAX_PAGES) + 1):
        try:
            more = client.get_data(
                "/v/exam/stats/user", classroom_id=classroom_id, exam_id=exam_id,
                page=page,
            )
        except Exception:  # noqa: BLE001  翻页失败降级保留已有名单，不让详情页打不开
            break
        if isinstance(more, dict):
            rows.extend(StatsUserRow.model_validate(r) for r in more.get("user_list") or [])
    return rows, data
