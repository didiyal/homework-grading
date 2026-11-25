# -*- coding: utf-8 -*-
"""雨课堂六端点封装单测（v0.2.0 Step 2）：脱敏 fixtures → 模型字段与分页聚合。

全 mock（FakeClient 路由到 tests/fixtures/yuketang/*.json），零真接口。
覆盖：
- courses_list 课程班级树映射；
- teach_log 原样返回（type=5 过滤在路由层，路由测试覆盖）；
- subj_problem_list 题目映射（ProblemID/Body）；
- subj_user_list 分页循环拉全量（page1 满 2 行 + page2 1 行）；
- correction 附件 filelist 拍平；
- page_students 按 num_pages 收敛；
- stats_basic / stats_user 宽松透传。
"""
from __future__ import annotations

import pytest

from app.errors import AppError
from app.integrations.yuketang import api
from tests.unit.ykt_common import FakeClient, load_fixture


@pytest.fixture()
def fake():
    return FakeClient({
        "/v2/api/web/courses/list": load_fixture("courses_list.json")["data"],
        "/v2/api/web/logs/teach/910001": load_fixture("teach_log.json")["data"],
        "/v/exam/stats/subj_problem_list": load_fixture("subj_problem_list.json")["data"],
        "/v/exam/correction": load_fixture("correction.json")["data"],
        "/v/exam/stats/basic": load_fixture("stats_basic.json")["data"],
        "/v/exam/stats/user": load_fixture("stats_user.json")["data"],
    })


def test_courses_list_tree(fake):
    courses = api.courses_list(fake)
    assert len(courses) == 2
    first = courses[0]
    assert first.id == 900001
    assert first.name == "测试课程A"
    assert [c.id for c in first.classrooms] == [910001, 910002]
    assert first.classrooms[0].students_count == 40
    assert courses[1].classrooms[0].name == "2026秋-(03)000T0003"


def test_teach_log_returns_raw_activities(fake):
    """api 层原样返回全部活动；type=5 过滤由路由层做（见 test_yuketang_routes）。"""
    acts = api.teach_log(fake, 910001)
    assert [a.type for a in acts] == [5, 14, 5]
    paper = acts[0]
    assert paper.id == 920001
    assert paper.courseware_id == 920001
    assert paper.title == "软件工程实验一(样例)"
    assert paper.finished == 73 and paper.unfinished == 7
    assert paper.problem_count == 1
    assert paper.is_single_paper == 1
    assert paper.deadline == "2026-10-01 23:59:59"
    # 请求参数符合探查事实（actype=-1 全量）
    path, params = fake.calls[-1]
    assert path == "/v2/api/web/logs/teach/910001"
    assert params["actype"] == -1


def test_teach_log_int_timestamps_coerced(fake):
    """真数据实测回归锚（2026-11-25）：logs/teach 真接口的 create_time/deadline
    是毫秒时间戳 int（fixtures 造的是字符串）——校验器必须两种都吃，否则
    真数据点班级列表直接 500（首轮实测踩中）。"""
    fake.routes["/v2/api/web/logs/teach/910001"] = {"activities": [{
        "type": 5, "id": 920001, "courseware_id": 920001,
        "title": "软件工程实验一(样例)",
        "create_time": 1794992643000, "deadline": 1794993000000,
        "finished": 73, "unfinished": 7, "total_score": 100,
        "problem_count": 1, "is_single_paper": True,
    }], "has_more": False}
    acts = api.teach_log(fake, 910001)
    assert len(acts) == 1
    a = acts[0]
    assert isinstance(a.create_time, str) and a.create_time != ""
    assert isinstance(a.deadline, str) and a.deadline != ""
    # 本地时间格式（YYYY-MM-DD HH:MM）
    assert len(a.create_time) == 16 and a.create_time[4] == "-" and a.create_time[10] == " "


def test_subj_problem_list(fake):
    problems = api.subj_problem_list(fake, 910001, 920001)
    assert len(problems) == 1
    p = problems[0]
    assert p.index == 1
    assert p.ai_can_correct_count == 73
    assert p.content.ProblemID == 930001
    assert p.content.Type == "ShortAnswer"
    assert "样例脱敏正文" in p.content.Body
    _, params = fake.calls[-1]
    assert params["classroom_id"] == 910001 and params["exam_id"] == 920001


def test_subj_user_list_paginates_full(fake):
    """page_size=2：page1 满 2 行 + page2 1 行 → 循环拉全 3 人。"""
    pages = {
        1: load_fixture("subj_user_list_page1.json")["data"],
        2: load_fixture("subj_user_list_page2.json")["data"],
    }
    fake.routes["/v/exam/stats/subj_user_list"] = lambda **params: pages[params["page"]]
    users = api.subj_user_list(fake, 910001, 920001, 930001, page_size=2)
    assert [u.user_id for u in users] == [940001, 940002, 940003]
    assert users[0].number == "202400000001"
    assert users[0].submit_time == "2026-10-09 23:57:48"
    assert users[1].score == 92  # score=-1 未批改语义在 940003
    assert users[2].score == -1
    # 请求了 2 页
    calls = [c for c in fake.calls if c[0] == "/v/exam/stats/subj_user_list"]
    assert [c[1]["page"] for c in calls] == [1, 2]
    assert all(c[1]["problem_id"] == 930001 for c in calls)


def test_subj_user_list_stops_on_undersized_page(fake):
    """单页不足 page_size 直接收敛，不多打一页。"""
    fake.routes["/v/exam/stats/subj_user_list"] = load_fixture("subj_user_list_page2.json")["data"]
    users = api.subj_user_list(fake, 910001, 920001, 930001, page_size=100)
    assert len(users) == 1
    calls = [c for c in fake.calls if c[0] == "/v/exam/stats/subj_user_list"]
    assert len(calls) == 1


def test_correction_flattens_filelist(fake):
    detail = api.correction(fake, 910001, 920001, user_id=940001, problem_id=930001)
    assert detail.content == ""
    assert len(detail.attachments) == 1
    att = detail.attachments[0]
    assert att.fileType == "docx"
    assert att.fileName == "202400000001-测试学生甲-软件工程实验一.docx"
    assert att.fileUrl.startswith("https://example.invalid/")
    _, params = fake.calls[-1]
    assert params == {
        "classroom_id": 910001, "exam_id": 920001,
        "user_id": 940001, "problem_id": 930001,
    }


def test_correction_without_attachments(fake):
    """attachments 缺失/空 → 空列表（纯文本提交）。"""
    fake.routes["/v/exam/correction"] = {"subj_result": {"content": "文本答案"}}
    detail = api.correction(fake, 910001, 920001, 940002, 930001)
    assert detail.content == "文本答案"
    assert detail.attachments == []


def test_page_students_collects_all_pages(fake):
    """num_pages=2 → 两页拉全 3 人（缺交基准名单）。"""
    pages = {
        1: load_fixture("page_students_page1.json")["data"],
        2: load_fixture("page_students_page2.json")["data"],
    }
    fake.routes["/api/open/classroom/member/page-students"] = (
        lambda **params: pages[params["page"]]
    )
    members = api.page_students(fake, 910001)
    assert [m.user_id for m in members] == [940001, 940002, 940003]
    assert members[0].school_number == "202400000001"
    assert members[0].tradition_class_name == "24计科1班"
    calls = [c for c in fake.calls if c[0] == "/api/open/classroom/member/page-students"]
    assert [c[1]["page"] for c in calls] == [1, 2]
    assert all(c[1]["role"] == 5 and c[1]["page_size"] == 100 for c in calls)


def test_page_students_single_page(fake):
    """num_pages=1 单页收敛（页大小 < page_size 也不会再翻页）。"""
    fake.routes["/api/open/classroom/member/page-students"] = {
        "count": 2, "student_count": 2, "num_pages": 1,
        "results": [
            {"user_id": 940001, "name": "测试学生甲", "school_number": "202400000001"},
            {"user_id": 940002, "name": "测试学生乙", "school_number": "202400000002"},
        ],
    }
    members = api.page_students(fake, 910001)
    assert len(members) == 2
    calls = [c for c in fake.calls if c[0] == "/api/open/classroom/member/page-students"]
    assert len(calls) == 1


def test_stats_passthrough(fake):
    """stats 摘要宽松透传（结构未实测，真数据 E2E 对照）。"""
    basic = api.stats_basic(fake, 910001, 920001)
    assert basic["finished"] == 73 and basic["unfinished"] == 7
    user = api.stats_user(fake, 910001, 920001)
    assert "score_distribution" in user


def test_non_dict_data_graceful_empty(fake):
    """data 形状异常（非 dict）→ 空结果不炸（防改版静默崩）。"""
    fake.routes["/v2/api/web/courses/list"] = None
    assert api.courses_list(fake) == []
    fake.routes["/v/exam/stats/basic"] = "weird"
    assert api.stats_basic(fake, 1, 2) == {}
